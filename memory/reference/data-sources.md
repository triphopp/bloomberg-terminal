# Data Sources — หาข้อมูลที่นี่ก่อนออกไปข้างนอก

**อัปเดตล่าสุด:** 2026-12-23 (§3.8 credit rating) · 2026-12-11 (§2 `/api/company/debt`; §3 OpenFIGI; §6 TRACE 401, ก.ล.ต. ไทย bond cursor) · 2026-10-13 (§1 เพิ่ม `get_calendar` / `calendar_add`; §3.2 หน้าประกาศวันงบของ Intel; §6 เว็บข่าวที่ต้องอ่านผ่าน Jina Reader) · 2026-10-10 (เพิ่ม §2 งบดุล / หนี้ / กระแสเงินสดของผู้ซื้อศูนย์ข้อมูล และวิธีอ่าน 10-K / 10-Q ทั้งฉบับ; §3.2 ส่วนผสมลูกค้าจากไฟลิ่ง; §6 กับดัก ir-stress และ XBRL รายไตรมาส) · 2026-10-09 (เพิ่ม §3.6 อุปสงค์ AI: รายได้ compute และผู้ใช้ของ AI lab; §6 cnbc transcript / amd blog) · 2026-10-07 (§3.4 ผู้ผลิตหน่วยความจำเกาหลี–ญี่ปุ่น; §3.5 หุ้นไทย; §6 Kabutan / invezz / barchart)
**ใช้เมื่อ:** ต้องหาข้อมูลอะไรก็ตาม — ตัวเลขมหภาค ประเทศ ดอกเบี้ย บริษัท ข่าว — ก่อนค้นเว็บ
**ใช้กับ:** ทุก agent (Claude, Codex, DeepSeek, …) ทั้งใน repo และผ่าน MCP
**ส่งผ่าน MCP:** ไฟล์นี้คือแหล่งเดียว — MCP `ceres` อ่านไฟล์นี้ตอนเรียก ให้บริการเป็น tool `get_data_sources` และ resource `spec://data-sources` (แก้ไฟล์แล้วมีผลทันที)

---

## 0. ลำดับการหา — ห้ามข้ามขั้น

| ขั้น | ที่ไหน | ทำไม |
|---|---|---|
| **1** | **MCP tools** (§1) | ผ่าน backend แล้ว — cache, negative-cache, `upstream_health` log, มี `source` ให้อ้างอิง |
| **2** | **Backend endpoints ที่มีอยู่แล้ว** (§2) — `curl http://127.0.0.1:9317/...` | ข้อมูลอยู่ในระบบแล้วแต่ยังไม่มี MCP tool |
| **3** | **External API ฟรีในรายการ** (§3 ไม่ต้องมี key → §4 ต้องมี key) | ผ่านการทดสอบแล้ว รู้ endpoint / ข้อจำกัด / กับดัก |
| **4** | ค้นเว็บ (WebSearch / WebFetch) | ท้ายสุดเท่านั้น — และถ้าเจอแหล่งใหม่ที่ใช้ได้ **เพิ่มลงไฟล์นี้** (§7) |

กฎที่ใช้ร่วมกับ MCP instructions: **free first**, **ทุกตัวเลขต้องมีแหล่ง + วันที่ของข้อมูล**, ห้าม scrape เว็บ paywall / ห้ามเลี่ยง rate limit.

---

## 1. MCP tools (`ceres`) — ขั้นแรกเสมอ

| ต้องการ | Tool |
|---|---|
| Quote, งบการเงิน, balance sheet, ข้อมูลบริษัท | `get_stock_data` |
| ราคาย้อนหลัง OHLCV | `get_price_history` |
| ข่าวรายหุ้น (7 แหล่ง) | `get_news` |
| ข่าวราย sector / theme (กลุ่มของ ROT) + tone เทียบ quadrant | `get_rotation_news` |
| ข่าวหุ้นรายตัวในกลุ่ม ROT (ตามน้ำหนัก) + tone รวมถ่วงน้ำหนัก | `get_rotation_stock_news` |
| อันดับหุ้นในกลุ่มตาม factor (momentum · quality · value · low vol) + สภาวะตลาด F&G/VIX/MOVE | `get_sector_screen` (`/api/rotation/screen`) |
| คำศัพท์ sentiment การเงิน (Loughran–McDonald) | ใช้แล้วใน `backend/headline_tone.py` — โหลดจาก wheel `pysentiment2` 0.1.1 บน PyPI (sha256 pinned) เพราะ Google Drive ของ SRAF ติด quota; ใช้ได้ฟรีเฉพาะงานวิจัย ห้าม commit ลง repo (public) |
| SEC filings (10-K/10-Q/20-F/8-K) | `get_filings` |
| Fundamentals แหล่งรอง (ต้องเทียบ SEC) | `get_fiscal_data` |
| ความสนใจการค้นหา / trending | `get_google_trends` · `get_trending_searches` |
| พอร์ตที่ถืออยู่ + ราคาสด | `get_positions` |
| ประวัติเทรดจาก DB — เริ่มที่ coverage; ยอดรวม / win rate เอาจาก stats เท่านั้น ห้ามบวกแถวเอง | `get_trade_coverage` · `get_trades` · `get_trade` · `get_trade_stats` · `get_option_trades` |
| ปฏิทินรวม: วันงบ / ปันผลของหุ้นใน thesis และพอร์ต, มหภาค (FOMC, CPI, NFP …), วันที่ thesis รออยู่, option หมดอายุ | `get_calendar` (อ่าน — กรองด้วย `category` / `kind` / `symbol` / `thesis_id`) · `calendar_add` (เพิ่มวัน) · วันงบของหุ้นนอก thesis: `get_stock_data(kind=earnings-calendar)` |
| สิ่งที่เคยค้นและจดไว้แล้ว | `zettel_search` · `zettel_by_source` · `graph_list` |
| สเปควิเคราะห์พื้นฐาน | `get_fundamental_spec` |

> ค้น `zettel_search` ก่อนเสมอ — ข้อมูลที่เคยหาแล้วพร้อมแหล่งอาจอยู่ใน knowledge base แล้ว

---

## 2. Backend endpoints ที่มีแล้ว (ยังไม่มี MCP tool) — base `http://127.0.0.1:9317`

ใช้ `127.0.0.1` ไม่ใช่ `localhost` (Python ช้า ~2s ต่อ call — ดู `gotchas.md`)

### มหภาคสหรัฐ / ตลาดดอกเบี้ย
| Endpoint | ได้อะไร | แหล่งต้นทาง | เวลาตอบ |
|---|---|---|---|
| `/api/macro` | Fed rate/stance, curve 10Y−2Y/10Y−3M, regime, CPI/NFP/PCE/GDP prints, ISM proxy | FRED | ~11s (cold) |
| `/api/macro/calendar` | ปฏิทิน FOMC/SEP/CPI/NFP/PCE/GDP/PPI/Retail/JOLTS/Claims + วันตามกฎ (option expiry, VIX settlement, ISM, FOMC minutes, EIA รายสัปดาห์) | FRED / Fed / คำนวณ | ~2s |
| `/api/rates/curve` | UST 11 tenor + JGB 15 tenor | FRED + MOF Japan | เร็ว |
| `/api/bonds/decomposition` | 10Y = expected real + breakeven + term premium (ACM) | NY Fed ACM | เร็ว |
| `/api/bonds/overview` · `/supply` · `/issuance` | credit leg, auctions, corporate issuance | FRED, fiscaldata, SEC EFTS | |
| `/api/crisis` | crisis level L0–3, STL FSI/NFCI, IG/HY OAS, breakeven, delinquency | FRED | ~6s |
| `/api/cycle` | วัฏจักรเศรษฐกิจสหรัฐตามนิยามทางการ: NBER, Sahm rule, recession probability, CFNAI, yield-curve probit, OECD CLI, output / unemployment gap (CBO), PCE เทียบเป้า 2%, policy rate เทียบ SEP longer-run + Taylor 1993, NFCI — พร้อมกฎ แหล่ง และสถิติย้อนหลังของแต่ละตัว | FRED + Yahoo | ~6s (cold) |
| `/api/world-breadth` | ตลาดหุ้นกี่ประเทศจาก 42 อยู่ต่ำกว่า / เหนือเส้น 50 และ 200 วัน ทั้งในสกุลตัวเองและดอลลาร์ + ย้อนหลัง 252 วัน — นับเอง เป็นบริบท ไม่ใช่สัญญาณ | Yahoo | ทันที (ดึงเบื้องหลัง ~3s) |
| `/api/tail-risk/signals` · `/macro-context` · `/vix-term` | risk composite, market events, VIX term | FRED / CBOE | |
| `/api/cot/snapshot` · `/history` · `/basis` | CFTC positioning (weekly, as-of Tue) | CFTC | เร็ว |
| `/api/fear-greed/history` | CNN Fear & Greed | CNN | เร็ว |
| `/api/polymarket/board` · `/api/polymarket/search?q=` | ความน่าจะเป็นจากตลาดทำนาย — Fed/rates, macro, trade, geo, companies, AI, politics, crypto ทุก outcome + Δ1d/1w | Polymarket | ~4s cold, 2 min cache |

### ประเทศ / ธนาคารกลาง / global
| Endpoint | ได้อะไร | แหล่งต้นทาง |
|---|---|---|
| `/api/sovereign/list` · `/api/sovereign/{CC}` | 40 ประเทศ (รหัส **ISO-2**: `TH` ไม่ใช่ `THA`) — GDP, growth, CPI, ว่างงาน, หนี้/GDP, fiscal, CA/GDP, FDI, reserves (เดือน), ext debt, credit/GDP + risk score | World Bank WDI (รายปี) |
| `/api/sovereign/compare?countries=TH,US&indicator=<key>` | เทียบตัวชี้วัดเดียวข้ามประเทศ (key ตาม `_WB_INDICATORS` ใน `routers/sovereign.py`) | World Bank — cold ~30s |
| `/api/central-banks/rates` · `/{bank}/rate` · `/{bank}/fx` | ดอกเบี้ยนโยบายหลายธนาคารกลาง | ECB, BoE, BoJ, BoC, RBA, SNB, Norges, SARB, CBR, Bundesbank, BdE, OeNB |
| `/api/central-banks/ecb/hicp` · `/ecb/yield-curve` | เงินเฟ้อ + yield curve ยูโร | ECB |
| `/api/central-banks/eurostat/energy-prices` · `/renewables` | ราคาพลังงาน EU | Eurostat |
| `/api/macro/global-yields` | 2/10/30Y หลายประเทศ + Δ1D | หลายแหล่ง |
| `/api/country-rotation/scores` | จัดอันดับประเทศ (country ETFs) | yfinance |

### ไทย
| Endpoint | ได้อะไร | หมายเหตุ |
|---|---|---|
| `/api/bot/rates` · `/rates/policy` · `/rates/interbank` | ดอกเบี้ยนโยบาย ธปท. + ข่าว กนง., interbank | ✅ |
| `/api/bot/auctions` | ประมูลพันธบัตร ธปท./รัฐบาล | ✅ |
| `/api/bot/statistics/search?keyword=` → `/series?category=` → `/observations?series_code=` | **ฐานสถิติ ธปท. ทั้งหมด** (GDP, BOP, สินเชื่อ, เงินเฟ้อ …) | ✅ ค้น "GDP" ได้หลายร้อย series |
| `/api/bot/fx/daily` · `/fx/monthly` | ค่าเงินบาทอ้างอิง | ❌ 403 — token ยังไม่ได้ subscribe API ตัวนี้ที่ BOT portal (ใช้ `/api/central-banks/.../fx` หรือ yfinance `THB=X` แทน) |
| `/api/bot/rates/thb-implied` · `/swap-point` | THB implied / swap point | ⚠️ ตอบ 200 แต่ค่าเป็น `null` |
| `/api/sec/...` · `/api/sec/v2/...` | ก.ล.ต.: กองทุน (NAV, พอร์ต, ค่าธรรมเนียม), หุ้นกู้, One Report (56-1), สินทรัพย์ดิจิทัล | ต้องมี `SEC_*` keys (มีแล้ว) |

### บริษัท
| Endpoint | ได้อะไร |
|---|---|
| `/api/company/filings/{symbol}` · `/xbrl/{symbol}` · `/outlook/{symbol}` | SEC filings + XBRL facts |
| `/api/stock/balance-sheet/{symbol}` · `/api/stock/financials/{symbol}` | งบดุลรายไตรมาส 5–6 งวด (`totalDebt` รวมสัญญาเช่า, `cash`, `shortTermInvestments`, `capitalLeaseObligations`) · `freeCashflow` รายไตรมาส — ใช้เทียบหนี้ปีต่อปีและ FCF ของผู้ซื้อหลายรายในครั้งเดียว (ใช้กับ Z-0259, TRACK K-0043 · ตรวจ 2026-10-10) |
| `/api/company/debt/{symbol}` | **หุ้นกู้รายตัวของบริษัทสหรัฐ** (2026-12-11): คูปอง ครบกำหนด ยอดคงค้างต่อ note จาก XBRL ของ 10-K ล่าสุด + หุ้นกู้ใหม่จาก 424B ที่ยื่นหลังวันงบ + OpenFIGI + ยอดรวม Yahoo — ไม่มีราคา / yield / rating รายตัว (ไม่มีแหล่งฟรี) · หน้าหุ้น → DEBT |
| `/api/ir-stress/{symbol}/exposure` | หนี้ เงินสด ดอกเบี้ยจ่าย EBIT อัตราส่วนความสามารถจ่ายดอกเบี้ย (ICR) และตารางครบกำหนดหนี้จาก XBRL — ⚠️ ใช้งบดุล **รายปี** ล่าสุด ดู §6 |
| เนื้อ 10-K / 10-Q ทั้งฉบับเป็นข้อความ | จากโฟลเดอร์ `backend`: `from routers.company_filings import _fetch_doc` แล้วส่ง URL ที่ได้จาก `get_filings` — ใช้ session และ User-Agent ของระบบ (WebFetch ตรงไป sec.gov มักถูกปฏิเสธ) · บันทึกลงโฟลเดอร์ชั่วคราวแล้วค้นด้วย Grep (ตรวจ 2026-10-10 กับ MU, NVDA, MSFT, META, AMZN, CRWV, ORCL, SNDK) |
| `/api/fiscal/{kind}/{symbol}` · `/api/fiscal/transcript/...` | Fiscal.ai (มีโควตารายวัน `FISCAL_AI_DAILY_LIMIT`) |
| `/api/webull/breadth` | Webull — advance/decline ของทั้ง 20 sector สหรัฐ + รวมทั้งตลาด (วันนี้, cache 60s) — ฟรีบน L1 |
| `/api/webull/flow?symbol=` | Webull — เงินเข้า/ออกรายวันของหุ้น/ETF สหรัฐ แยกตามขนาดออเดอร์ 5 วันล่าสุด (นิยามขนาดไม่เปิดเผย → ใช้เป็นบริบท) |
| `/api/webull/depth?symbol=&depth=` | Webull OpenAPI — order book (bid/offer levels) หุ้น/ETF สหรัฐเท่านั้น; ต้องมี key + access token; เกิน 1 ระดับต้องซื้อ OpenAPI TotalView (ยิงจริงแล้ว 2026-10-08: L1 ใช้ได้ด้วย "Nasdaq Basic - Non Display" ฟรี) |

---

## 3. External API ฟรี — ไม่ต้องมี key (ขั้นที่ 3)

ถ้าจะเขียนโค้ดดึงจริง → ทำเป็น backend endpoint (`requests` เพื่อให้ `upstream_health` เห็น + negative cache) อย่าให้ frontend ยิงตรง

| แหล่ง | Base URL | ข้อมูลเด่นสำหรับภาพรวม | ตัวอย่าง query | หมายเหตุ |
|---|---|---|---|---|
| **IMF SDMX** ⭐ | `https://api.imf.org/external/sdmx/2.1` | 102 datasets: **WEO** (GDP, CPI, หนี้/GDP, CA, ว่างงาน + ประมาณการ 2 ปี), CPI รายเดือน, BOP, IIP, **COFER**, FSI, GFS, IRFCL, ER, REO รายภูมิภาค (APDREO) | `/data/IMF.RES,WEO/THA.NGDP_RPCH.A?startPeriod=2025` + header `Accept: application/vnd.sdmx.data+csv;version=1.0.0` | ~1.5s. ประเทศใช้ **ISO-3**. ผลมี `PUBLICATION_DATE`, `LATEST_ACTUAL_ANNUAL_DATA`, `SUGGESTED_CITATION` — ใช้อ้างอิงได้เลย. รายชื่อ dataset: `/dataflow/all/all/latest` (Accept JSON) |
| **World Bank v2** | `https://api.worldbank.org/v2` | WDI, หนี้ต่างประเทศ (IDS), ธรรมาภิบาล (WGI), ~70 sources | `/country/THA/indicator/NY.GDP.MKTP.KD.ZG?format=json&mrv=5` | รายปี ช้ากว่าจริง 1 ปี. WGI ต้องระบุ `source=` ให้ถูก (รายชื่อ `/sources?format=json`) |
| **BIS** | `https://stats.bis.org/api/v2` | ดอกเบี้ยนโยบายทุกประเทศ, **credit-to-GDP gap**, debt service ratio, ราคาอสังหา, สินเชื่อข้ามพรมแดน | `/data/dataflow/BIS/WS_CBPOL/1.0/M.TH?lastNObservations=2&format=csv` | สัญญาณเตือนวิกฤตสินเชื่อ |
| **OECD SDMX** | `https://sdmx.oecd.org/public/rest` | **Composite Leading Indicators**, แรงงาน, Economic Outlook | `/data/OECD.SDD.STES,DSD_STES@DF_CLI/USA.M.LI...AA...H?lastNObservations=2&format=csvfilewithlabels` | มี rate limit ต่อชั่วโมง — cache นาน |
| **Eurostat** | `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data` | HICP, GDP, แรงงาน EU | `/prc_hicp_manr?geo=EA&coicop=CP00&lastTimePeriod=2` | JSON-stat |
| **ECB Data API** | `https://data-api.ecb.europa.eu/service` | ดอกเบี้ย, yield curve, HICP | `/data/FM/B.U2.EUR.4F.KR.DFR.LEV?lastNObservations=1&format=csvdata` | มีใน backend แล้ว (§2) |
| **US Treasury Fiscal Data** | `https://api.fiscaldata.treasury.gov/services/api/fiscal_service` | หนี้สาธารณะ, auctions, งบรัฐบาลกลาง | | มีใน backend แล้ว (bonds) |
| **UN Comtrade** (preview) | `https://comtradeapi.un.org/public/v1/preview` | ส่งออก/นำเข้ารายคู่ค้า รายสินค้า | `/C/A/HS?reporterCode=764&period=2024&flowCode=X&cmdCode=TOTAL` (764 = ไทย) | จำกัดจำนวนแถว |
| **Our World in Data** | `https://ourworldindata.org/grapher/<chart>.csv` | ข้อมูลระยะยาว (ประชากร, พลังงาน, GDP per capita) | `/gdp-per-capita-worldbank.csv?csvType=filtered` | เป็นข้อมูลรวบรวม — อ้างแหล่งต้นทางที่ OWID ระบุ |
| **BLS v2** | `https://api.bls.gov/publicAPI/v2` | CPI, การจ้างงานสหรัฐ | `/timeseries/data/CUUR0000SA0?latest=true` | ไม่มี key = 25 req/วัน |
| **DBnomics** (สำรอง) | `https://api.db.nomics.world/v22` | รวม >80 หน่วยงาน | `/series/IMF/WEO:latest/THA.NGDP_RPCH.pcent_change?observations=1` | ⚠️ `WEO:latest` = 2025-04 (ช้ากว่า IMF 1 รอบ) — ใช้เมื่อต้นทางล่มเท่านั้น |
| **SEC EDGAR** | `https://data.sec.gov` · `efts.sec.gov` | filings, XBRL companyfacts | | มีใน backend + MCP แล้ว — ต้องส่ง User-Agent พร้อมอีเมลติดต่อ · ⚠️ companyfacts ไม่มี fact แบบมิติ (`DebtInstrumentAxis`) — หุ้นกู้รายตัวต้องอ่าน `*_htm.xml` + `*_lab.xml` ในโฟลเดอร์ของไฟลิ่ง (`backend/company_debt.py`) |
| **OpenFIGI** | `https://api.openfigi.com/v3/search` (POST JSON `{"query":"INTEL CORP","securityType2":"Corp"}`) | รายชื่อหุ้นกู้ทุกตัวที่มี FIGI ของผู้ออก: ticker = `INTC 4.875 02/10/28` (คูปอง + วันครบกำหนด), FIGI, ชนิด | ผลลัพธ์ทีละ 100 แถว + `next` cursor | ✅ ตรวจ 2026-12-11 · ไม่มี key = **5 search/นาที** (429 + header `ratelimit-reset`) · ไม่มียอดคงค้าง · หุ้นกู้ที่ไถ่ถอนก่อนกำหนดยังขึ้นเป็นของที่ยังไม่ครบ · หุ้นกู้ที่ออกในนามหน่วยงานอื่น (municipal bond ของรัฐ Oregon/Arizona ให้ INTC) ไม่อยู่ · ชื่อคล้ายกันปนมา (INTELSAT) → กรองด้วย root ของ ticker · ใน backend แล้ว: `/api/company/debt/{symbol}` |
| **Semafor RSS** | `https://www.semafor.com/rss.xml` | พาดหัวข่าวโลก/ธุรกิจ/เทค/พลังงาน/จีน/อ่าวอาหรับ ~280 ข่าว ย้อน ~10 วัน มี `<category>` | — (feed เดียวทั้งเว็บ) | ✅ ตรวจ 2026-12-10 · อยู่ใน NEWS → MACRO แล้ว (`_RSS_FEEDS` + กรองหมวดด้วย `_RSS_CATEGORIES`, `routers/news.py`) · ไฟล์ ~1 MB เพราะมีบทความเต็มใน `content:encoded` — ใช้แค่พาดหัว/ลิงก์ ไม่เก็บตัวบทความ · `/feed`, `/rss`, feed รายหมวด → 404 |
| **NY Fed Survey of Market Expectations** | `https://www.newyorkfed.org/markets/market-intelligence/survey-of-market-expectations` → `/medialibrary/media/markets/survey/2026/oct-2026-data.xlsx` | dealer + นักลงทุน ก่อนทุก FOMC: เส้นทาง fed funds รายประชุม, PCE, GDP, ว่างงาน, CPI 5y / 5y5y, โอกาสถดถอย, งบดุล Fed (median + p25/p75 + distribution) | ไฟล์เดือนล่าสุดจากหน้า index | ✅ 2026-12-17 · ผลออกช้ากว่าวันสำรวจ ~3 สัปดาห์ · `value_tag` ตรงกันข้ามรอบ · ใช้แล้วใน `/api/news/research` |
| **Atlanta Fed GDPNow** | FRED series `GDPNOW` (ทุก vintage) | คาดการณ์ GDP q/q ต่อปีของไตรมาสที่ยังไม่ประกาศ อัปเดตหลายครั้งต่อเดือน | `series/observations?series_id=GDPNOW&realtime_start=2026-01-01&realtime_end=9999-12-31` | ✅ 2026-12-27 · อยู่ใน backend แล้ว (`macro_forecasts.py`) · หยุดที่ advance estimate · พลาดกลาง ~0.44 จุด (20 ไตรมาส) · เป็นแบบจำลอง ไม่ใช่ consensus |
| **Cleveland Fed Inflation Nowcast** | `https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_year.json` (`_month`, `_quarter`) | คาดการณ์รายวัน CPI / core / PCE / core PCE รายเดือน + ตัวเลขจริง | ไฟล์เดียวทุกเดือนตั้งแต่ 2013 | ✅ 2026-12-27 · อยู่ใน backend แล้ว · CPI y/y = ดัชนีไม่ปรับฤดูกาล (`CPIAUCNS`) · พลาดกลาง 0.05–0.08 จุด |
| **BEA release schedule** | `https://apps.bea.gov/API/signup/release_dates.json` | วันประกาศทุกชุดของ BEA (GDP, PCE …) ล่วงหน้าทั้งปีถัดไป | — | ✅ 2026-12-27 · FRED ลอกตารางปีถัดไปช้า · BLS มี `.ics` แต่ปฏิเสธสคริปต์ (403) — ใช้หน้าเว็บอ่านด้วยตา → `event_calendar.PUBLISHED_DATES` |
| **Philadelphia Fed SPF** | `https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/spf-q4-2026` | median ของนักพยากรณ์ ~30 ราย รายไตรมาส รอบนี้เทียบรอบก่อน (GDP, ว่างงาน, payrolls, CPI/PCE, โอกาส GDP ติดลบ) | ประวัติเต็ม: `/-/media/FRBP/Assets/Surveys-And-Data/survey-of-professional-forecasters/historical-data/medianLevel.xlsx` | ✅ 2026-12-17 · ใช้แล้วใน `/api/news/research` |
| **BofA FMS · Bloomberg Markets Pulse · JPM Treasury Client Survey · Goldman Research** | Google News RSS `search?q=…` (คำค้นใน `backend/research_feed.py` `NEWS`) | เฉพาะพาดหัวที่สื่อเขียนถึง — ตัวรายงานเป็นของลูกค้า | `site:goldmansachs.com/insights/articles when:60d` | ✅ 2026-12-17 · "MLIV Pulse" ไม่มีพาดหัวใหม่ตั้งแต่ มิ.ย. 2025 ใช้ "Markets Pulse" · JPM แทบไม่ถูกเอ่ยชื่อในพาดหัว |
| **BofA fund manager cash · Bull & Bear Indicator** | ไม่มี API ฟรี — อ่านจากข่าว: Bing News RSS `news/search?q=…&format=RSS` (ลิงก์ตรงถึงสำนัก) + Google News RSS → เปิดหน้าข่าว | ตัวเลขตามที่สื่อพิมพ์ + สำนัก + วันที่ | `BofA fund manager survey cash level` · `BofA Hartnett Bull Bear Indicator` | ✅ 2026-12-28 · อยู่ใน backend แล้ว (`bofa_press.py`, `/api/news/research` → `figures`) · cash เจอแทบทุกเดือน · เกณฑ์ cash เป็นของ BofA เอง: ซื้อเมื่อ ≥ 5.0% ขายเมื่อ ≤ 4.0% (สไลด์ FMS มี.ค. 2025, `elements.visualcapitalist.com/wp-content/uploads/2025/03/1742733306354.pdf`); ปี 2017 ใช้ 4.5 / 3.5 · Bull & Bear ข่าวพิมพ์แค่บางสัปดาห์ (ราว 1 ใน 3) และสำนักขัดกันได้ (16 ต.ค. 2026: 8.1 กับ 7.4) · ❌ Investing.com, Benzinga, MEXC → 403 |
| **Market breadth ทั่วโลก** | Yahoo: กองทุนประเทศ 42 ตัว (EWJ, EWZ, THD …) + `XXXUSD=X` | จำนวนตลาดที่ต่ำกว่าเส้น 50 และ 200 วัน | — | ✅ 2026-12-28 · อยู่ใน backend แล้ว (`/api/world-breadth`) · นับเอง ไม่ใช่ Global Breadth Rule ของ BofA (ต่างกัน 6–28 จุดเมื่อเทียบในปี 2026) · PGAL เลิกซื้อขาย |
| **RSS ข่าวมหภาค (อยู่ใน MACRO แล้ว)** | `feeds.bloomberg.com/{markets,economics}/news.rss` · `ft.com/markets?format=rss` · `rss.nytimes.com/services/xml/rss/nyt/Economy.xml` · `scmp.com/rss/92/feed` · `investinglive.com/feed/` · `federalreserve.gov/feeds/press_all.xml` | พาดหัวตลาด/เศรษฐกิจ/Fed — Bloomberg, FT ได้แค่พาดหัว (paywall) · NYT, investingLive, Fed มี `<category>` | — | ✅ ตรวจ 2026-12-10 · ❌ WSJ `feeds.a.dj.com` หยุดอัปเดต (ข่าวล่าสุดเก่า ~680 วัน) · Barron's, Guardian, IMF → 403 · Calculated Risk Blogger feed เก่าเกือบปี · Nikkei Asia RSS ไม่มีวันที่ · Axios ~1 MB ไม่มีหมวด |
| **Polymarket Perps** | `https://api.perpetuals.polymarket.com` (WS `wss://ws.perpetuals.polymarket.com/v1/ws`) | perpetual futures 24/7 ~99 สัญญา: crypto 41 · หุ้นสหรัฐ/เกาหลี 40 (NVDA MU TSM SKHYNIX SAMSUNG …) · index 6 (SP500 NAS100 EWY SOXL DRAM) · commodity 7 (ทอง เงิน WTI Brent, ค่าเช่า GPU H100/B200/B300) · pre-IPO 5 (OPENAI DATABRICKS PERPLEXITY COGNITION ANDURIL). ต่อสัญญา: mark / index / last, **funding รายชั่วโมง**, OI, **long_count / short_count** (จำนวนบัญชี) · book, trades, klines, book-depth history · `exchange-stats` = volume / OI / fees ทั้งตลาด | `/v1/info/instruments` · `/v1/info/tickers` (ทุกตัวในครั้งเดียว) · `/v1/info/funding?instrument_id=6&start_timestamp=<ms>` · `/v1/info/klines?instrument_id=6&interval=1d&start_timestamp=0` · `/v1/info/book?instrument_id=6&depth=10` · `/v1/info/exchange-stats?start_timestamp=&end_timestamp=` (≤31 วัน) | ✅ ตรวจ 2026-12-10 · ไม่ต้องมี key, ~130 ms · rate limit 1,000 weight/นาที/IP (book 2–20 ตามความลึก) · ตัวเลขเป็น string (บางตัวมี 0 ต่อท้ายยาว → `Decimal`) · `instrument_id` ≠ ลำดับในเอกสาร (BTC = 6 ไม่ใช่ 1) — อ่านจาก instruments เสมอ · funding เรียงใหม่→เก่า, ≤100 แถว, `more` = เลื่อนด้วย `end_timestamp` · klines ≤1000 แถว (1m 5m 1h 1d ใช้ได้), ย้อนถึง 2026-05-29 · book-history เริ่ม 2026-05-05 · funding หลายตัวติดค่าพื้น 0.00000625/ชม. (equity/commodity) หรือ 0.0000125 (crypto) = ค่าตั้งต้น ไม่ใช่แรงซื้อ · ใน backend แล้ว: `/api/perps/*` (`polymarket_perps.py`) — PERP ในช่องค้นหา + แถบบนหน้าหุ้น |

### 3.1 เอเชีย — ข่าวภาษาท้องถิ่น / เงินของนักลงทุนแต่ละประเทศ (ทดสอบ 2026-09-30)

board/forum ทุกแหล่ง **ต้องตรวจ ToS ก่อนใช้**

| แหล่ง | Base URL / ตัวอย่าง | ได้อะไร | หมายเหตุ |
|---|---|---|---|
| Google News RSS (JP/KR/HK/CN) | `news.google.com/rss/search?q=<คำ>&hl=ja&gl=JP&ceid=JP:ja` · `hl=ko&gl=KR&ceid=KR:ko` · `hl=zh-HK&gl=HK&ceid=HK:zh-Hant` · **`hl=zh-CN&gl=CN&ceid=CN:zh-Hans`** | พาดหัวภาษาท้องถิ่น | ✅ · ฉบับ zh-CN = สื่อจีนแผ่นดินใหญ่ (新浪财经, 东方财富, 华尔街见闻) |
| **Naver (KR)** | `m.stock.naver.com/api/news/stock/005930?pageSize=5&page=1` | ข่าวรายหุ้นเกาหลี (JSON) | ✅ |
| **Naver investor trend (KR)** ⭐ | `m.stock.naver.com/api/stock/005930/trend?pageSize=5` | **ต่างชาติ/สถาบัน/รายย่อย ซื้อสุทธิรายหุ้นรายวัน** + % ต่างชาติถือ | ✅ ข้อมูล flow รายหุ้นที่ดีที่สุดในเอเชียที่หาได้ฟรี |
| **JPX investor type (JP)** | `jpx.co.jp/markets/statistics-equities/investor-type/` → `stock_1_w_*.xlsx` | ต่างชาติ/รายย่อย/สถาบัน ซื้อขายสุทธิ **ระดับตลาด** รายสัปดาห์ | ✅ ไฟล์ Excel |
| **JPX margin (JP)** | `jpx.co.jp/markets/statistics-equities/margin/` → `YYYYMMDD_mtdaily.xlsx` | ยอด margin รายวัน | ✅ |
| **HKEX Stock Connect** | `hkex.com.hk/eng/csm/DailyStat/data_tab_daily_YYYYMMDDe.js` | **Southbound ซื้อ/ขายแยก** รายวัน (เงินจีนเข้าหุ้นฮ่องกง) | ✅ · Northbound มีแค่ turnover รวม ไม่แยกซื้อ/ขาย |
| Eastmoney search (CN) | `search-api-web.eastmoney.com/search/jsonp?...` | ข่าวภาษาจีนแผ่นดินใหญ่ | ❌ match ทีละตัวอักษร แล้วคืน 0 ทุกคำค้น แม้ 茅台 (2026-10-01) — ใช้ Google News zh-CN แทน |
| Eastmoney datacenter (CN) | `datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_RZRQ_LSHJ&columns=ALL` | ยอด margin หุ้น A รายวัน | ✅ |
| Kabutan (JP) | `kabutan.jp/stock/news?code=7203` | ข่าวรายหุ้นญี่ปุ่น (HTML) | ✅ 200 · ตรวจ ToS ก่อน parse |
| Naver 종목토론 (KR) | `m.stock.naver.com/front-api/discussion/list?discussionType=domesticStock&itemCode=005930` | กระทู้รายย่อย | ✅ 200 · ตรวจ ToS ก่อน |

---

### 3.2 หน่วยความจำ / AI hardware (ทดสอบ 2026-10-02)

| แหล่ง | URL / ตัวอย่าง | ได้อะไร | หมายเหตุ |
|---|---|---|---|
| **Artificial Analysis provider benchmarks** | `https://artificialanalysis.ai/models/gpt-oss-120b/providers` · `https://artificialanalysis.ai/methodology/endpoint-accuracy-index` | ความเร็ว, first chunk, ราคา, accuracy index และวิธีวัด | ตรวจ 2026-10-06; dynamic snapshot ต้องระบุวันที่/บริบท ตัวเลข summary/table อาจไม่ตรงกัน; index ไม่ใช่ probability of success และไม่ใช่ hardware-only quality test |
| **Baseten engineering benchmarks** | `https://www.baseten.co/blog/how-we-made-the-fastest-gpt-oss-on-nvidia-gpus-60-percent-faster/` | Speculative decoding และ workload/hardware configuration | บทความ 2025-10-24 ตรวจ 2026-10-06; vendor benchmark ใช้ทดสอบคำอ้างเชิงสถาปัตยกรรม ไม่ใช่ matched-SLA TCO |
| **SEC XBRL companyfacts** (inventory/COGS) | `data.sec.gov/api/xbrl/companyfacts/CIK0002023554.json` (SNDK) · `CIK0000723125` (MU) · `CIK0001652044` (GOOGL) | `InventoryNet` + `CostOfGoodsAndServicesSold` รายไตรมาส → คำนวณ DIO ได้ทันที | ✅ ต้องส่ง User-Agent พร้อมอีเมล · ไตรมาส 4 ต้องลบยอดสะสม 9 เดือนออกจากปีเต็ม |
| **SK hynix บน EDGAR** | CIK `0002120882` (SKHY) · F-1 `000119312526280172/d32785df1.htm` | งบ IFRS (inventory, cost of sales รายปี + Q1/26) · 6-K รายเหตุการณ์ | ⚠️ XBRL มีแค่ namespace `ffd` ไม่มี `us-gaap` — ต้อง grep HTML · 6-K ส่วนใหญ่เป็นประกาศย่อย ไม่ใช่งบ |
| **NVIDIA หน้าสเปกผลิตภัณฑ์** | `nvidia.com/en-us/data-center/vera-rubin-nvl72/` · `/gb300-nvl72/` | HBM/LPDDR ต่อ GPU/ชั้นวาง · โรงงาน 100 MW = 40K GPU = fast memory 42 PB | ✅ WebFetch อ่านได้ · ตัวเลขเป็น "up to" (เพดาน) |
| **Micron prepared remarks (PDF)** | `s25.q4cdn.com/621799436/files/doc_financials/2026/q4/Q4-FY26-Prepared-Remarks.pdf` | ไทม์ไลน์โรงงาน, bit growth อุตสาหกรรม | WebFetch คืน binary → บันทึกไฟล์แล้วใช้ `pypdf` แยกข้อความ |
| **arXiv (งานวิชาการ HBF / KV cache)** | `arxiv.org/abs/<id>` (บทคัดย่อ) · `arxiv.org/html/<id>` (เนื้อเต็ม พารามิเตอร์อุปกรณ์) — เช่น `2609.25782`, `2608.11668`, `2609.39131`, `2607.10186` | แบบจำลอง HBF: bandwidth, latency, อายุ, ความร้อน, ผลต่องาน agent | ✅ WebFetch (ตรวจ 2026-10-07) · ตัวเลขเปลี่ยนระหว่าง v1/v2 — ระบุฉบับ · เป็นแบบจำลอง ยังไม่มีชิปจริง |
| **Tom's Hardware ผ่าน Jina Reader** | `https://r.jina.ai/https://www.tomshardware.com/...` | เนื้อบทความ (สเปก HBF สามเกรด, Hot Chips) | ✅ ตรวจ 2026-10-07 · WebFetch ตรงได้แค่เมนู เนื้อถูกตัด |
| **Yahoo estimates = S&P Global MI** | `help.yahoo.com/kb/finance-for-web/SLN2310.html` | ยืนยันว่าคอนเซนซัสใน `get_stock_data(estimates/analyst)` มาจาก S&P Global Market Intelligence | ใช้ตอบว่า "คอนเซนซัสมาจากใคร" |
| **ส่วนผสมลูกค้าและผู้จ่ายจากไฟลิ่ง** (ทดสอบ 2026-10-10) | Micron 10-K: Item 1A + Note 20 (หน่วยธุรกิจ) + Note 21 (ลูกค้า ≥10%) + หมายเหตุ revenue (RPO, เงินมัดจำ SCA) · NVIDIA 10-Q: Note "Revenue by Market Platform" (Hyperscale เทียบ AI Clouds, Industrial & Enterprise) + Note Guarantees · Microsoft 10-K: หมายเหตุ related party (รายได้และลูกหนี้จาก OpenAI) · Amazon 10-Q: Note 1 (backlog ของ AWS, ภาระของ OpenAI / Anthropic) · Meta / Oracle / CoreWeave 10-Q: "not yet commenced" (สัญญาเช่านอกงบ) | ใครซื้อเครื่อง ใครเช่ากำลัง และภาระนอกงบดุล — ตัวเลขปฐมภูมิของแผนที่ผู้จ่าย | ค้นคำ `10% or more`, `not yet commenced`, `remaining performance obligations`, `OpenAI`, `Anthropic` · ไม่มีบริษัทใดแยกสัดส่วน neocloud / AI lab ตรง ๆ — ใช้กับ Q-0051, K-0044, หน้า `memory-payer-map-2026-10-10` |
| **หน้าประกาศวันงบของ Intel (IR)** | `intc.com/news-events/press-releases/detail/<id>/<slug>` — ค้น "Intel to Report Third-Quarter 2026 Financial Results" | วันและเวลาประกาศงบที่บริษัทยืนยัน (ออกราวสามสัปดาห์ก่อนวันงบ) | ✅ WebFetch (ตรวจ 2026-10-13) · ปฏิทิน Yahoo ให้วันประมาณที่คลาดได้หนึ่งสัปดาห์ (22 → 29 ต.ค. 2026) — เปิดหน้านี้ก่อนตั้งวันเป็น CONFIRMED |
| **Platformonomics "Follow the CAPEX" scoreboard** | `platformonomics.com/2026/07/follow-the-capex-q2-2026-scoreboard/` (URL เปลี่ยนตามไตรมาส — ค้น "Follow the CAPEX Q3 2026 scoreboard") | capex รายไตรมาสของ Amazon · Microsoft · Alphabet · Meta ในหน้าเดียว + แนวทางทั้งปี + คำพูดเรื่องปีถัดไป | ✅ WebFetch (ตรวจ 2026-10-08) · ออกราวสิ้นเดือนหลังรายสุดท้ายประกาศ · แหล่งรอง: นิยามต่างกันรายบริษัท (รวม / ไม่รวม finance lease) และไตรมาสก่อนหน้าให้เป็น %QoQ — ตัวเลขที่ใช้ตัดสินให้เทียบ 8-K · ใช้กับ TRACK K-0040 |
| **Tom's Hardware / Investing.com (ข่าว foundry — Terafab, TSMC, Intel 14A, AMD Venice)** | `r.jina.ai/https://www.tomshardware.com/tech-industry/semiconductors/<slug>` · `investing.com/news/stock-market-news/<slug>` | ลำดับเหตุการณ์ + คำพูดจากโพสต์ X + การขยับของราคาหุ้นรายวัน | ✅ ตรวจ 2026-10-08 · Investing.com เปิดตรงได้ · ไม่มีเอกสารปฐมภูมิของ Terafab (ไม่มี 8-K ของ Intel เรื่องเงื่อนไขสัญญา) — ใช้กับ Q-0045 ถึง Q-0047 |

### 3.3 อ่านเนื้อหน้าเว็บ (ทดสอบ 2026-10-05)

| แหล่ง | Endpoint | ได้อะไร | ผล |
|---|---|---|---|
| Stock Analysis earnings transcripts | `https://stockanalysis.com/stocks/{symbol}/transcripts/` | บันทึกคำพูด CEO/CFO และ Q&A พร้อมวันที่ call | ✅ CBRS Q2/2026 ตรวจ 2026-10-06; เป็น transcript ที่ผู้เผยแพร่ถอดคำพูด ควรเทียบ guidance ตัวเลขกับ 8-K/IR ที่เป็นเอกสารบริษัท |
| Jina Reader | `https://r.jina.ai/<url>` (header `Accept: text/plain`) | เนื้อหน้าเว็บเป็น markdown — หน้า JavaScript และ PDF ด้วย | ✅ ไม่ต้องมี key · ❌ บล็อก `news.google.com` · paywall (WSJ, Barron's) ไม่ผ่าน · ใช้ผ่าน `backend/web_reader.py::read_page` (ลองดึงตรงก่อน แล้วค่อย fallback) |
| Google News link → URL จริง | `web_reader.resolve_news_link(url)` | URL ของสำนักข่าวจากลิงก์ `news.google.com/rss/articles/<id>` | ✅ ~1 วินาที/ลิงก์ |
| ค้นเว็บทั่วไปแบบไม่มี key | DuckDuckGo / Brave / Yahoo HTML, Bing RSS | — | ❌ ทุกเจ้าบล็อก script หรือคืนผลไม่ตรง — ใช้ §4 Tavily/Brave |

### 3.4 ผู้ผลิตหน่วยความจำเกาหลี–ญี่ปุ่น: งบ คอนเซนซัส ส่งออก (ทดสอบ 2026-10-07)

thesis `MEM-KRJP` (Samsung · SK hynix · Kioxia) ใช้แหล่งชุดนี้ — ตัวเลขที่จับตาอยู่ใน TRACK K-0035 ถึง K-0039

| แหล่ง | URL / ตัวอย่าง | ได้อะไร | หมายเหตุ |
|---|---|---|---|
| **คอนเซนซัสเกาหลี (FnGuide) ผ่านข่าว** | `koreajoongangdaily.com` (EN) · `biz.heraldcorp.com/article/<id>` (KR) · `en.fnnews.com/news/<id>` | คอนเซนซัสกำไรดำเนินงาน/รายได้ของ Samsung และ SK hynix + ประมาณการรายโบรกเกอร์ (Citi, IBK, Goldman) | ✅ WebFetch อ่านได้ทั้งสามเว็บ · ค้นด้วยคำเกาหลี `3분기 영업이익 컨센서스` ได้ตัวเลขตรงกว่าคำอังกฤษ · สื่อเกาหลีตัดสิน beat/miss ด้วย FnGuide ไม่ใช่ S&P ที่ Yahoo ใช้ |
| **Samsung งบเบื้องต้น** | `news.samsung.com/global/samsung-electronics-announces-earnings-guidance-for-<first\|second\|third\|fourth>-quarter-<ปี>` | รายได้รวม + กำไรดำเนินงานรวม (ไม่มีรายส่วน) | ออกราววันที่ 7–8 หลังสิ้นไตรมาส ก่อนตลาดเกาหลีเปิด (7 เม.ย. · 7 ก.ค. · 8 ต.ค. 2026) · บริษัทไม่ประกาศวันล่วงหน้า · ⚠️ WebFetch ตรง → timeout 60s; ผ่าน `r.jina.ai/https://news.samsung.com/...` อ่านได้ (ตรวจ 2026-10-08 รอบ third-quarter-2026) |
| **คำพูดผู้บริหารใน call ของ Samsung / SK hynix (ภาษาอังกฤษ)** | `en.edaily.co.kr/news/<id>/` · `wccftech.com/<slug>/` | ภาพปีถัดไป, สัญญายาว + เงินล่วงหน้า, HBM — สิ่งที่ข่าวแจกไม่มี | ✅ WebFetch ทั้งสองเว็บ (ตรวจ 2026-10-08) · Edaily เป็นคำแปลด้วย AI จากเกาหลี ถ้อยคำอาจไม่ตรง · Wccftech อ้างโพสต์ X อีกชั้น — ติดป้ายแหล่งรอง ยังไม่มีแหล่ง transcript เต็มที่ดึงได้ |
| **ส่งออกเกาหลีรายเดือน** | `koreatimes.co.kr/economy/<yyyymmdd>/…` · KED Global | ส่งออกรวม + เซมิคอนดักเตอร์ ($, % YoY) จากกระทรวงการค้า อุตสาหกรรมและทรัพยากร | ✅ ออกวันที่ 1 ของเดือนถัดไป · ตัวเลข 10 วัน / 20 วันแรกจากศุลกากรราววันที่ 11 และ 21 · เป็นดอลลาร์ จึงไม่ถูกรบกวนด้วยค่าเงินวอน |
| **Kioxia IR calendar** | `kioxia-holdings.com/en-jp/ir/calendar.html` · `/ja-jp/ir/calendar.html` | วันประกาศงบที่บริษัทยืนยัน | ✅ WebFetch · ⚠️ ลงวันล่วงหน้าไม่นาน (7 ต.ค. 2026 ยังไม่มีวันงบไตรมาส 2 ปีงบ 2026) — ระหว่างรอใช้ `get_stock_data(285A.T, earnings-calendar)` เป็นค่าประมาณ |
| **ราคาหุ้น .KS / .T และ KRW=X** | `/api/stock/history/{sym}?period=1y&interval=1d` (backend) | ราคาปิดรายวัน — ใช้คำนวณ lead-lag เอเชีย→สหรัฐ และค่าเฉลี่ยค่าเงินรายไตรมาส | ✅ · ⚠️ history ของหุ้น .KS ช้ากว่า quote 1–2 วันทำการ (6 ต.ค. มีใน `/api/stock/quote` แต่ history ถึง 2 ต.ค.) |
| **ปฏิทินงบของหุ้นเกาหลี (Yahoo)** | MCP `get_stock_data(<sym>.KS, earnings-calendar)` | วันงบโดยประมาณ + ประวัติ EPS surprise | ⚠️ เวลาเป็นเวลาสหรัฐ = วันถัดไปในเกาหลี (`2026-07-29 16:00` ของ Samsung = 30 ก.ค. เวลาเกาหลี) · ไม่มีวันงบเบื้องต้นของ Samsung · EPS ของ SK hynix มีรายการนอกการดำเนินงานปน ใช้กำไรดำเนินงานแทน |

### 3.5 หุ้นไทย: บทวิเคราะห์ ผู้ถือหุ้น งบประมาณรัฐ (ทดสอบ 2026-10-07)

ใช้ครั้งแรกกับ `TASCO.BK` — MCP `get_news` คืนข่าวหุ้น .BK แทบไม่ได้ (1 รายการ ปี 2023) และ `ownership` ไม่มีรายชื่อผู้ถือ ต้องออกมาที่แหล่งชุดนี้

| แหล่ง | URL / ตัวอย่าง | ได้อะไร | หมายเหตุ |
|---|---|---|---|
| **Globlex research (PDF)** | `globlex.co.th/research/research_<id>_1_<yyyymmdd> <SYM>_U_EN.pdf` | บทวิเคราะห์เต็ม: ประมาณการ 3 ปี, งบย่อ, ราคาเป้าหมาย, ผู้ถือหุ้นใหญ่ | ✅ WebFetch คืน binary แต่บันทึกไฟล์ให้ → เปิดด้วย Read (`pages`) อ่านได้ทั้งตารางและกราฟ |
| **Kasikorn Securities** | `kasikornsecurities.com/th/research/thai-stocks/company-analysis/research-<yyyymmdd>-<id>` | สรุปบทวิเคราะห์ (คำแนะนำ, ราคาเป้าหมาย, เหตุผล) | ✅ WebFetch |
| **หน้า IR ของบริษัท (ผู้ถือหุ้น)** | `tipcoasphalt.com/investor-relations/shareholder-information/major-shareholder/?lang=en` | ผู้ถือหุ้น 10 อันดับ + วันปิดสมุด | ✅ WebFetch · หน้า board ของเว็บเดียวกัน → 404 |
| **InfoQuest / RYT9** | `infoquest.co.th/<ปี>/<id>` · `ryt9.com/tag/<SYM>` | ข่าวงบรายไตรมาส + คำอธิบายของบริษัท | ✅ WebFetch |
| **ข่าวหุ้นธุรกิจ (kaohoon)** | `r.jina.ai/https://www.kaohoon.com/news/<id>` | ข่าวกลุ่มหุ้น + มุมมองโบรกเกอร์ | ⚠️ WebFetch ตรง → 403; ผ่าน Jina Reader อ่านได้ · ฉบับอังกฤษ `kaohooninternational.com` เปิดตรงได้ |
| **งบประมาณรัฐ / คมนาคม** | `thansettakij.com/economy/megaproject/<id>` · `thairath.co.th/news/governmentpolicy/<id>` | วงเงินกระทรวง, งบผูกพันรายกรม, รายการโครงการ | ✅ WebFetch · ตัวเลขรายกรมต่างกันตามขั้นของงบ (คำขอ / ร่าง / พ.ร.บ.) — ระบุขั้นทุกครั้ง |
| **OFAC recent actions** | `ofac.treasury.gov/recent-actions/<yyyymmdd>` | ชื่อและวันที่ของ general license ที่ออก/แก้ | ✅ WebFetch ได้แค่ชื่อ — เงื่อนไขอยู่ใน PDF ที่ลิงก์ |

### 3.6 อุปสงค์ AI: รายได้ compute และผู้ใช้ของ AI lab (ทดสอบ 2026-10-09)

ใช้กับโมเดล ผู้ใช้ → GW → GPU → หน่วยความจำ (Z-0249) และโน้ต RISK เรื่องระยะเวลาของอุปสงค์ AI — ตัวเลขของบริษัทนอกตลาดทั้งหมดเป็นแหล่งรอง ให้ติดป้ายทุกครั้ง

| แหล่ง | URL / ตัวอย่าง | ได้อะไร | หมายเหตุ |
|---|---|---|---|
| **Reuters ผ่าน Euronext Live** | `live.euronext.com/en/financial-news/<slug>` | เนื้อข่าว Reuters เต็ม (เช่น หนังสือชี้ชวน Anthropic: รายได้ตามการใช้ / ค่าสมาชิก, ภาระ compute) | ✅ WebFetch · ใช้เมื่อ reuters.com และสื่อที่ลงต่อ (เช่น lufkindailynews → 429) เปิดไม่ได้ |
| **Investing.com (สรุป FT / Bloomberg)** | `investing.com/news/stock-market-news/<slug>` | ประโยคหลักของข่าว paywall พร้อมเวลา (เช่น FT: รายได้ OpenAI $50bn) | ✅ WebFetch · เป็นสรุป ไม่ใช่ต้นฉบับ |
| **investingLive (สรุป Bloomberg)** | `investinglive.com/news/<slug>/` | รายละเอียดข่าว Bloomberg (เช่น Oracle ขนก๊าซด้วยรถบรรทุก) | ✅ WebFetch |
| **Seoul Economic Daily (EN)** | `en.sedaily.com/international/<yyyy>/<mm>/<dd>/<slug>` | สรุปตลาดสหรัฐรายวัน: SOX, ดัชนี, หุ้นชิปรายตัว | ✅ WebFetch · ออกราว 06:00 KST หลังตลาดสหรัฐปิด |
| **SiliconANGLE** | `siliconangle.com/<yyyy>/<mm>/<dd>/<slug>/` | ตัวเลขที่ OpenAI เปิดเอง (compute GW และรายได้ต่อปี รายปี) | ✅ WebFetch · แทน openai.com และ datacenterdynamics.com ที่ 403 |
| **Barchart ผ่าน Yahoo Finance** | `finance.yahoo.com/technology/ai/articles/<slug>.html` | สรุป call ของ NVIDIA (รายได้ต่อ GW ต่อรุ่น) | ✅ WebFetch · สรุป ไม่ใช่ transcript |
| **The Decoder / BleepingComputer** | `the-decoder.com/<slug>/` · `bleepingcomputer.com/news/artificial-intelligence/<slug>/` | ต้นทุน compute ต่อบัญชี, การเปลี่ยนโควตาของ Claude Code พร้อมคำพูดของ Anthropic | ✅ WebFetch |
| **Constellation Research** | `constellationr.com/insights/news/<slug>` | ตัวเลขผู้ใช้ที่ OpenAI ประกาศ (Codex รายสัปดาห์) | ✅ WebFetch · อ่านค่าในกราฟไม่ได้ |
| **log การใช้งานของ Claude Code ในเครื่อง** | `~/.claude/projects/**/*.jsonl` (ช่อง `message.usage`) | token ที่ใช้จริงต่อโมเดล → มูลค่าตามราคา API | ✅ นับเฉพาะตัวเลข ไม่อ่านเนื้อหา · ได้แค่เครื่องนั้นและเฉพาะ Claude Code |
| **โพสต์ Facebook สาธารณะ** | ลิงก์ `web.facebook.com/share/p/<id>/` ผ่าน browser pane | ข้อความโพสต์เต็ม | ✅ อ่านได้โดยไม่ต้อง login (WebFetch ไม่ได้) · เป็นแหล่งรอง ต้องตรวจกับต้นทาง |

### 3.7 ใครอยู่ในกลุ่มไหน: GICS / ETF holdings / หมวดของ SET (ทดสอบ 2026-10-23)

ใช้กับ MKT → STRUCTURE → ROT (รายชื่อหุ้นในแต่ละกลุ่ม) — รายละเอียดและผลตรวจ `reference/rotation-groups.md`

| แหล่ง | URL | ได้อะไร | ผล |
|---|---|---|---|
| **State Street holdings รายวัน** | `https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-<ticker>.xlsx` (xlk, xlf, kbe, xhb, xrt, spy …) | holdings ทุกตัว: ชื่อ ticker CUSIP SEDOL น้ำหนัก จำนวนหุ้น + วันที่ "As of" | ✅ GET ธรรมดา ไม่ต้องมี key · อ่านผ่าน `/api/rotation/constituents` แล้ว (§2) · ตัด cash / money market / futures ออก |
| **SET sector composition** | หน้า `set.or.th/en/market/index/set/<industry>/<sector>` → XHR `/api/set/index/<sector>/composition?lang=en` | สมาชิกทุกตัวของหมวด + industry + sector + market cap ของ SET เอง | ⚠️ เปิดได้ใน browser เท่านั้น — script โดน 403 (Incapsula) ห้ามหาทางเลี่ยง · snapshot อยู่ที่ `backend/reference_data/set_sectors.tsv` |
| **วันจ่ายปันผลหุ้นไทย** (2026-12-23) | `https://www.settrade.com/th/equities/quote/<SYM>/rights-benefits` | XD · record · **วันจ่าย** · บาท/หุ้น ย้อนหลัง ~3 ปี + ที่ประกาศแล้ว (ข้อมูลของ SET เอง) | ✅ script เปิดได้, robots.txt อนุญาต — ข้อมูลอยู่ใน `window.__NUXT__` (ค่าเป็น argument ของฟังก์ชัน; ตัวอ่าน `backend/dividend_dates.py`). ❌ `/api/set/…` ของ settrade และ set.or.th ตอบ 403 |
| **วันจ่ายปันผลหุ้น / ETF US** (2026-12-23) | `https://data.alpaca.markets/v1/corporate-actions?types=cash_dividend` | `ex_date` `payable_date` `rate` รวมงวดที่ประกาศล่วงหน้า | ✅ แผนฟรีใช้ได้ (`alpaca_client.cash_dividends`). Yahoo `calendar` จับคู่ XD กับการจ่ายงวดถัดไปได้ (MU) |
| Yahoo `funds_data.top_holdings` | yfinance | top 10 ของกองทุนใดก็ได้ + น้ำหนัก | ✅ แค่ 10 ตัว — ต้องบอกว่าเป็น top 10 |
| ❌ Yahoo `sector` / heatmap sectors | `info.sector`, screener | หมวดแบบ Morningstar | ไม่ใช่ GICS ไม่ใช่ SET — ห้ามใช้จัดกลุ่ม ROT. EQUITY ANALYSIS → COMPARE ใช้ industry / sector ของ Yahoo กับหุ้นนอกไทย (หน้าบอกว่าเป็นของ Yahoo), หุ้นไทยใช้หมวดของ SET |
| **Yahoo screener แบบ record** (2026-12-29) | POST `query1.finance.yahoo.com/v1/finance/screener` + `includeFields` + `useRecordsResponse=true` | งบ 12 เดือนล่าสุด ~35 ช่อง (margin, growth, EV/EBITDA, ROE, หนี้ …) ของทั้งอุตสาหกรรมในคำขอเดียว หน้า 250 ตัว หรือถามเป็นรายชื่อ ticker ข้ามตลาดได้ | ✅ อ่านผ่าน `/api/peers` (`backend/peers.py`) — กับดักอยู่ใน `gotchas.md` |
| **Yahoo assetProfile** (2026-12-29) | `query2.finance.yahoo.com/v10/finance/quoteSummary/{sym}?modules=assetProfile` → `longBusinessSummary` | คำบรรยายว่าบริษัททำอะไร ภาษาอังกฤษ มีทั้งหุ้นไทยและญี่ปุ่น | ✅ อ่านผ่าน `backend/business_text.py` เท่านั้น (คิวเดียว 4 ตัวต่อวินาที เก็บ 120 วัน) — ยิง 2,500 ตัวใน 30 วินาทีโดน 429 ทั้งเครื่อง. ❌ 10-K ที่เอ่ยชื่อคู่แข่ง: ขาดและผิดบ่อย (MSFT ไม่มีชื่อ, NVDA ได้ Micron ซึ่งเป็น supplier) |
| **EPS GAAP + non-GAAP รายไตรมาส** (2026-12-29) | `/api/company/eps/{sym}` · MCP `get_stock_data(sym, "eps")` | GAAP จาก SEC (`EarningsPerShareDiluted`) คู่กับ non-GAAP จาก Yahoo `get_earnings_dates` ปรับแตกพาร์แล้ว มี Q4 | ✅ หุ้นสหรัฐ: เทียบกับข่าวประกาศงบแล้ว non-GAAP ตรง 26/28, GAAP ตรง 16/16. ไทย ญี่ปุ่น ADR และ V / BRK มีชุดของ Yahoo ชุดเดียว ไม่รู้ฐาน. รายการที่ทำให้สองแบบต่างกัน (ค่าหุ้นพนักงาน ค่าตัดจำหน่าย) ยังไม่มี — อยู่ในตาราง reconciliation ของ 8-K เท่านั้น |

### 3.8 Credit rating (ทดสอบ 2026-12-23)

| แหล่ง | URL | ได้อะไร | ผล |
|---|---|---|---|
| **ก.ล.ต. ไทย** | `/api/sec/v2/bond/credit-ratings?efft_date=YYYY-MM-DD` หรือ `?bond_id=` | rating หุ้นกู้ไทยรายตัว + วันที่มีผล (ไม่บอกว่าใครเป็นผู้จัด) · จับคู่ผู้ออกด้วย `/bond/involve-parties?bond_id=` | ✅ `efft_date` ในการทดสอบคืนรายการตั้งแต่วันนั้นเป็นต้นไป · หน้าละ 100 · `cursor` หน้าถัดไปยัง 400 (§6) |
| **FRED — ICE BofA OAS แยกชั้น rating** | `BAMLC0A1CAAA` · `BAMLC0A2CAA` · `BAMLC0A3CA` · `BAMLC0A4CBBB` · `BAMLH0A1HYBB` · `BAMLH0A2HYB` · `BAMLH0A3HYC` | spread รายวันของแต่ละชั้น AAA → CCC | ✅ เป็นรายชั้น ไม่ใช่รายบริษัท |
| **Damodaran — ประเทศ** | `pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.html` | rating ประเทศของ Moody's + default spread | ✅ ไฟล์ที่เห็นลงวันที่ 2026-01-05 — ไม่ใช่ rating ปัจจุบัน |
| **Damodaran — ตาราง ICR → rating** | `.../datafile/ratings.html` | ช่วง interest coverage → rating สังเคราะห์ + spread | ✅ ใช้กับ ICR ของ `/api/ir-stress/{symbol}/exposure` ได้ — เป็นค่าประมาณ ห้ามเรียกว่า rating ของ S&P |
| **SEC full-text search** | `efts.sec.gov/LATEST/search-index?q=…&forms=10-K` | หาไฟลิ่งที่บริษัทพูดถึง rating ของตัวเอง | ⚠️ การค้นใช้ได้ (200) แต่ยังไม่ได้ยืนยันว่าอ่านตัวอักษร rating ออกมาได้ — ลองเปิด 10-K 2 ฉบับ (DPL, KDP) อ่านได้ไม่ถึงส่วนหนี้ |
| **Egan-Jones 17g-7** | `17g7-xbrl.egan-jones.com/download-xbrl` → zip | ประวัติ rating ของ Egan-Jones | ⚠️ ลิงก์เปิดโดยไม่ต้อง login (ไฟล์ 2026-12-21) — ยังไม่ได้เปิดไฟล์หรืออ่านเงื่อนไขการใช้ |
| **Google News RSS — การปรับ credit rating** | `news.google.com/rss/search?q=<บริษัท> S&P credit rating when:30d` | พาดหัวข่าวการปรับเกรด / CreditWatch / outlook พร้อมวันที่ (NVDA AA → AA- 2026-12-22 ขึ้นในวันเดียวกัน) | ✅ จับเหตุการณ์ได้ · เป็นข่าว ไม่ใช่ข้อมูลจาก S&P ตรง · บริษัทที่ไม่มีข่าวจะไม่รู้เกรดปัจจุบัน |
| ❌ S&P Global Ratings | `disclosure.spglobal.com/ratings/en/regulatory/ratingshistory` | ประวัติ rating ตามกฎ SEC 17g-7(b) (ช้า 12 เดือน) | script โดน 403 · browser เด้งไปหน้า login — ห้ามหาทางเลี่ยง |
| ❌ S&P Quality Rankings (เกรดหุ้นสามัญ A+ → D — คนละตัวกับ credit rating) | — | เกรดจากการเติบโตและความสม่ำเสมอของกำไร + ปันผล 10 ปี | ยังไม่พบแหล่งฟรีให้เครื่องอ่าน (ค้น 2026-12-23) · ปรากฏใน CFRA STARS report (คู่มือฉบับ 2026 หน้า 6: `schwab.wallst.com/Client/Content/Documents/CFRAStockReportGuide.pdf`) ซึ่งโบรกเกอร์บางเจ้าให้ลูกค้าอ่าน |
| ❌ ESMA European Rating Platform | `registers.esma.europa.eu` | rating รายตัวจากหลายเจ้า | มี captcha และไม่มีช่องให้เครื่องอ่าน (ESMA80-196-5819 ข้อ 39–42) — คนเปิดดูเองได้ |
| ❌ ratingshistory.info | — | CSV รวมทุกเจ้า | 403 (ตรวจ 2026-12-23) |

## 4. ฟรีแต่ต้องมี key

| แหล่ง | สถานะในระบบ | ข้อมูล |
|---|---|---|
| **Tavily / Brave Search** | ⬜ ยังไม่มี key — ใส่ `TAVILY_API_KEY` หรือ `BRAVE_API_KEY` ใน `backend/.env` (free tier) | ค้นเว็บทั่วไปสำหรับ NEWS → ASK (`web_search` tool) — ไม่มี key ก็ยังค้นข่าว + เปิดอ่านหน้าเว็บได้ |
| **ธปท. (BOT API Portal)** | ✅ มี `BOT_*_TOKEN` ใน `backend/.env` — rates / auctions / statistics ใช้ได้; **FX ยังไม่ได้ subscribe** | ข้อมูลเศรษฐกิจไทยทั้งหมด → ใช้ผ่าน §2 |
| **federalreserve.gov — FOMC** | ✅ ไม่ต้องใช้ key | ผลประชุมแต่ละรอบ: แถลงการณ์ `newsevents/pressreleases/monetary<YYYYMMDD>a.htm` (target range, ขึ้น/ลด/คง, โหวต, ผู้ค้าน) · **dot plot รายคน** Figure 2 ของ `monetarypolicy/fomcprojtabl<YYYYMMDD>.htm` (มีถึงปี 2012; วันต้องตรงวันประชุมจริง). ระบบอ่านแล้วใน `backend/fomc_decisions.py` → CAL. FRED มีแค่สรุป SEP (`FEDTARMD` median · `FEDTARMDLR` · `FEDTARRH/RL` · `FEDTARCTH/CTL/CTM` · `FEDTARRM`) และลงช้ากว่าเว็บ Fed หลายวัน (ตรวจ 2026-12-10) |
| **federalreserve.gov — ปฏิทินผู้พูด (Board)** | ✅ ไม่ต้องใช้ key | `json/calendar.json` (ไฟล์เดียว มี BOM — อ่านด้วย `utf-8-sig`, entity ซ้อนสองชั้น) = ข้อมูลหลังหน้า `newsevents/calendar.htm`: speech / discussion / testimony ของกรรมการ Board 7 คน (ประธาน รองประธาน ผู้ว่าการ) พร้อมวัน เวลา ET หัวข้อ สถานที่ ลิงก์ถ่ายทอด + Beige Book + วันออก H.* / G.* + FOMC. **ลงล่วงหน้าแค่ 1–3 สัปดาห์** (ตรวจ 2026-12-11: มีถึง 16 ธ.ค.) และ**ไม่มีประธานเฟดสาขา 12 แห่ง**. ระบบอ่านแล้วใน `backend/fed_board_calendar.py` → CAL (FEDSPEAK · TESTIMONY · BEIGE) |
| **เว็บเฟดสาขา 12 แห่ง — การพูดของประธานสาขา** | ⚠️ ไม่มีที่รวม | แต่ละสาขาลงในเว็บตัวเอง คนละรูปแบบ ส่วนใหญ่เป็นคลังคำพูดที่ผ่านไปแล้ว. ตรวจ 2026-12-11: NY `newyorkfed.org/newsevents/speeches` · Boston · Philadelphia · Cleveland · Chicago · Minneapolis · Dallas · SF ตอบ 200; Richmond / Atlanta หน้าเดิม 404; St. Louis / Kansas City ไม่ตอบ (น่าจะกันบอท). ยังไม่ได้ต่อเข้าระบบ |
| **FRED** | ✅ `FRED_API_KEY` | series สหรัฐเกือบทั้งหมด — ผ่าน §2. วันประกาศของ release ใดๆ (รวมวันในอนาคต): `fred/release/dates?release_id=…&include_release_dates_with_no_data=true`; series อยู่ release ไหน: `fred/series/release?series_id=…` — ตาราง series → release ที่ backend อ่านอยู่ใน `backend/fred_release_dates.py` (ขึ้น CAL) |
| **ก.ล.ต. (SEC TH)** | ✅ `SEC_*` keys | กองทุน, หุ้นกู้, One Report — ผ่าน §2 |
| **Fiscal.ai** | ✅ `FISCAL_AI_API_KEY` (โควตารายวัน) | fundamentals, transcripts — ผ่าน MCP |
| **Webull OpenAPI (TH)** | ✅ `WEBULL_APP_KEY` + `WEBULL_APP_SECRET` + token (2FA ในแอป) | L2 depth US stocks/ETFs — docs: developer.webull.co.th; ไม่มี SET, ไม่มี option depth. **Option quote เรียลไทม์มี** ที่ `/openapi/market-data/option/snapshot` (category `US_OPTION`) แต่ต้องสมัคร US_OPTION (OPRA, เสียเงิน) ใน Webull — ยิงจริง 2026-11-30 ได้ 403 `MARKET_DATA_NOT_SUBSCRIBED`; `/market-data/stocks/*` และ `/market-data/snapshot` ตอบ 417 `UNSUPPORTED_CATEGORY` กับ US_OPTION |
| **Yahoo pricing WebSocket** (`backend/quote_stream.py`) | ✅ ไม่ต้องมี key | หุ้น/ETF/คริปโต ช้า 1–2 วินาที. รับ option contract (OCC symbol เช่น `SPY261231C00600000`, quote_type 13, มี bid/ask) ได้ แต่ **ช้า ~15 นาทีพอดี (903–908 วินาที)** — วัดจริง 2026-11-30; contract ที่ไม่ค่อยมีคนเทรดอาจไม่มี tick เลยในหลายนาที |
| **Alpha Vantage** | ✅ `ALPHA_VANTAGE_API_KEY` | ราคา / fundamentals สำรอง |
| EIA | ⚠️ `EIA_API_KEY` ยังไม่ตั้ง — ใช้ `DEMO_KEY` (10 ครั้ง/ชม.) | น้ำมัน สต๊อก พลังงานสหรัฐ — มีแล้วที่ `/api/tail-risk/oil` (สต๊อก crude/gasoline/distillate/Cushing/SPR, กำลังผลิต, refinery util, demand รายสัปดาห์ เทียบ 5 ปี) |
| BEA / Census | ❌ ยังไม่มี | GDP สหรัฐละเอียด, ค้าปลีก |
| FAO | ❌ ยังไม่มี (401) | อาหาร / เกษตรโลก |

---

## 5. หาอะไร → ไปที่ไหน (ลัด)

| คำถาม | ที่แรก | สำรอง |
|---|---|---|
| GDP / เงินเฟ้อ / หนี้ / ดุลบัญชีเดินสะพัด **+ ประมาณการ** ของประเทศ | IMF SDMX WEO | World Bank (`/api/sovereign`) |
| โครงสร้างประเทศระยะยาว (reserves, FDI, ext debt, credit/GDP) | `/api/sovereign/{CC}` | World Bank v2 ตรง |
| ภาพรวมเศรษฐกิจไทยล่าสุด (รายเดือน/ไตรมาส) | `/api/bot/statistics/*` | IMF SDMX (CPI, QNEA) |
| ดอกเบี้ยนโยบาย | `/api/central-banks/rates` · `/api/bot/rates` | BIS WS_CBPOL |
| วัฏจักรเศรษฐกิจ / leading indicator | OECD CLI | `/api/macro` (ISM proxy) |
| ความเสี่ยงสินเชื่อ / ฟองสบู่ | `/api/crisis` (US) | BIS credit gap / DSR / property |
| ทุนสำรองโลก / สกุลเงินทุนสำรอง | IMF COFER | — |
| การค้าระหว่างประเทศรายคู่ค้า | UN Comtrade | IMF IMTS |
| Yield / curve | `/api/rates/curve` · `/api/macro/global-yields` | ECB / FRED |
| Positioning / sentiment | `/api/cot/*` · `/api/fear-greed` · `/api/polymarket/board` | — |
| ข้อมูลบริษัท | MCP `get_stock_data` · `get_filings` | `/api/company/*` · Fiscal.ai |
| หุ้นในหมวด / sector ETF / หมวดของ SET | `/api/rotation/constituents?market=US|TH&id=<ETF หรือรหัส SET>` | State Street xlsx · หน้า SET ใน browser (§3.7) |

---

## 6. กับดักที่เจอแล้ว

- **IMF DataMapper** (`imf.org/external/datamapper/api/v1`) — ส่ง User-Agent แบบเบราว์เซอร์ → 403 (Akamai); ใช้ได้กับ UA ปกติแต่ช้า ~10s และคืนทุกประเทศ → **ใช้ IMF SDMX แทน**
- **รหัสประเทศไม่เหมือนกัน** — backend `/api/sovereign` = ISO-2 (`TH`), IMF / World Bank ตรง = ISO-3 (`THA`), UN Comtrade = ตัวเลข M49 (`764`)
- **FRED series ที่ถูกลบ** ถูก retry ซ้ำไม่รู้จบถ้าไม่ negative-cache (เคสจริง `BAMLHE00EHY0D`, ดู `CLAUDE.md`)
- **FRED release/dates ของปีที่ยังไม่มาถึง** ตอบ `[]` (200) จนกว่า FRED จะลงตาราง — ไม่ใช่ error; `realtime_start` ในอนาคตใช้ได้ (ตรวจ 2026-11-25)
- **FRED ตอบ 200 แต่ไม่ใช่ JSON** (หน้า maintenance, เคส 2026-10-21) — requests hook นับเป็นสำเร็จ; โค้ดที่ parse ต้องจับ `ValueError` เอง
- **OI รายสไตรค์ของ option บนฟิวเจอร์ส (COMEX ทอง ฯลฯ)** — ห้ามเขียนโปรแกรมดึงจาก cmegroup.com: Data Terms of Use ห้าม script / bot / AI ถ้าไม่ได้รับอนุญาตเป็นลายลักษณ์อักษร (ตรวจ 2026-12-25); FTP สาธารณะไม่มี OI รายสไตรค์; Yahoo ไม่มี option ของ `GC=F`. ใช้ OI ของกองที่ถือของจริงแทน (`/api/options/GC=F/proxy-levels` ← GLD) หรือซื้อจากผู้ที่มีสิทธิ์ขาย (Databento `GLBX.MDP3`, CME DataMine)
- **ข้อมูลรายปีของ World Bank ช้ากว่า 1 ปี** — ตัวเลขปีล่าสุดอาจยังว่าง; ระบุปีของข้อมูลทุกครั้ง
- **WEO ออกปีละ 2 รอบ** (เม.ย. + ต.ค.) — ระบุ vintage (`PUBLICATION_DATE`) ทุกครั้งที่อ้างประมาณการ
- **openai.com/index/* และ datacenterdynamics.com → 403** กับ WebFetch (ตรวจ 2026-10-02) — ใช้ข่าวแจกของคู่สัญญาแทน (nvidianews.nvidia.com, AMD 8-K บน EDGAR)
- **หนังสือชี้ชวน Anthropic ยังเป็นแบบลับ** — ไม่อยู่บน EDGAR (ตรวจ 2026-10-02); ตัวเลขที่เห็นมาจาก Reuters/Fortune ที่ได้อ่านฉบับรั่ว → แหล่งรอง
- ข้อมูลมีปัญหา/ช้า/หาย → อ่าน `logs/upstream.jsonl` ก่อน (`python backend/scripts/upstream_report.py`)

---

- **KKP (ธนาคารของ Dime) เรทแลกเงิน** `bank.kkpfg.com/en/exchange-rates` — ข้อมูลจริงมาจาก `/Utility/GetExchangeRate?date=YYYY-MM-DD&lang=th` (17 รอบ/วัน, TT buy/sell) แต่ **403 จาก bot protection เมื่อเรียกจาก backend/curl** (ตรวจ 2026-09-30) — ห้ามพยายามเลี่ยง; เปิดดูในเบราว์เซอร์ได้อย่างเดียว. และ **ไม่ใช่เรทที่ Dime ใช้แสดงยอด**: 2026-09-30 Dime app = 33.55 ต่อ USD ขณะที่ KKP รอบ 17 ของ 29 ก.ย. = 33.45/33.74

- **Bing News RSS `mkt=zh-CN`** คืน HTML (ภาษาไทยตาม locale เครื่อง) ไม่ใช่ RSS — ใช้ Eastmoney แทนสำหรับข่าวจีนแผ่นดินใหญ่
- **Northbound Stock Connect** ไม่มีตัวเลขซื้อ/ขายสุทธิรายวันแล้ว (HKEX ให้แค่ turnover) — อย่าหาต่อ
- **Eastmoney 股吧 `gbapi`** ตอบ 200 แต่ list ว่างด้วย parameter แบบง่าย — ยังไม่ได้หา parameter ที่ถูก
- **Baidu Index** (ความสนใจการค้นหาในจีน) ต้อง login — ไม่มีตัวแทนฟรีของ Google Trends สำหรับจีนแผ่นดินใหญ่
- **`/api/ir-stress/{symbol}/exposure` ใช้งบดุลรายปีล่าสุด** — บริษัทที่กู้เร็วจะได้หนี้ต่ำกว่าจริงมาก (Alphabet: $59.3bn สิ้นปี 2025 เทียบ $112.8bn ณ มิ.ย. 2026 · CoreWeave: $29.8bn เทียบ $51.6bn) และ ICR เป็นของปีบัญชีล่าสุด ไม่ใช่ของหนี้ปัจจุบัน ⇒ ตัวเลขหนี้ล่าสุดให้เอาจาก `/api/stock/balance-sheet/{symbol}` → `quarterly[0]` (ตรวจ 2026-10-10)
- **`/api/company/xbrl/{symbol}` ให้ `operating_cash_flow` / `capex` รายไตรมาสไม่ครบ** — หลายบริษัทได้เฉพาะไตรมาสแรกของปีบัญชี (งบกระแสเงินสดใน 10-Q เป็นยอดสะสม) และ `capex` ของ AMZN / NVDA คืนข้อมูลปี 2015–2020 เพราะ tag เปลี่ยน — FCF รายไตรมาสให้ใช้ `/api/stock/financials/{symbol}` แทน (ตรวจ 2026-10-10)
- **ข้อมูลของ Yahoo ช้ากว่าไฟลิ่งได้หนึ่งไตรมาส** — 2026-10-10 งบของ AMZN ยังเป็นไตรมาสสิ้น มี.ค. ทั้งที่ 10-Q ไตรมาส 2 ยื่นแล้วตั้งแต่ 31 ก.ค. — ตรวจ `endDate` ทุกครั้งก่อนรวมหลายบริษัท
- **Kabutan หน้า信用残** (`kabutan.jp/stock/kabuka?code=285A&ashi=shin`) → WebFetch ได้ 403 (ตรวจ 2026-10-07) — ยอด margin รายหุ้นของญี่ปุ่นยังไม่มีแหล่งที่ดึงเองได้ ตัวเลขที่ใช้มาจากข่าว (Nikkei / Seoul Economic Daily)
- **forbes.com → 403** และ **investor.sandisk.com ข่าวแจก → timeout 60s** กับ WebFetch (ตรวจ 2026-10-07) — ใช้ TrendForce News / EE Times ที่รายงานต่อแทน และติดป้ายแหล่งรอง
- **TrendForce News แบบ JSON** (ตรวจ 2026-12-10): `https://www.trendforce.com/news/wp-json/wp/v2/posts?per_page=100&_fields=date_gmt,title,link,excerpt,categories` — ข่าวสด ฟรี ไม่ต้องใช้ key; RSS `/news/feed/` ค้างที่ 2026-07-01 อย่าใช้; `search=` โดน 403; UA แบบ `python-requests` โดน 403 (ใช้ UA ของ `backend/rss.py`); หมวด `/wp-json/wp/v2/categories` (DRAM 12 · NAND 13 · AI 62 · 1727 = ฉบับภาษาจีน). ใน NEWS → WATCHLIST เป็นแหล่ง `TF`
- **invezz.com → 403** และ **barchart.com/story/news/… คืนหน้าว่าง** กับ WebFetch (ตรวจ 2026-10-07)
- **cnbc.com transcript → 403**, **amd.com/en/blogs/… → timeout 60s**, **news.futunn.com คืนหน้าว่าง** กับ WebFetch (ตรวจ 2026-10-09) — คำพูดของ CFO OpenAI ใน Mad Money และบล็อก CPU:GPU ของ AMD จึงยังเป็นแหล่งรองผ่านสรุปของสื่ออื่น
- **Option chain นอกเวลาตลาดสหรัฐ: Yahoo ให้ OI = 0, bid/ask = 0, IV เป็นค่าหลอก** (ตรวจ 2026-12-02 04:40 ET: SPY 288/288, INTC 182/182 สัญญา) — OI ใช้ได้เฉพาะ 09:30–16:00 ET; ของที่ต้องใช้ OI ทั้งวันอ่านจาก snapshot ของรอบตลาดล่าสุด (`backend/option_oi.py`, `/api/options/{symbol}/gex`)
- **CBOE delayed quotes** `cdn.cboe.com/api/global/delayed_quotes/options/<SYM>.json` → 307 ไป `cdn-api.cboe.com` → **403 (Cloudflare bot)** จาก curl (ตรวจ 2026-12-02) — ห้ามพยายามเลี่ยง; ยังไม่มีแหล่ง OI/gamma ฟรีที่อ่านได้นอกเวลาตลาด
- **cnbc.com (บทความข่าว), techspot.com, news.futunn.com** — WebFetch ตรงได้ 403 หรือหน้าว่าง แต่ผ่าน `r.jina.ai/<url>` อ่านได้ (ตรวจ 2026-10-13) · **thestreet.com, stocktwits.com/news-articles, benzinga.com, computerweekly.com, technetbooks.com → 403** ทั้งตรงและไม่ได้ลองทางอื่น — ใช้ฉบับที่ลงซ้ำบน `finance.yahoo.com` (Benzinga, Motley Fool) หรือ `tradingview.com/news` (Stocktwits) แทน
- **หุ้นกู้สหรัฐรายตัว — สิ่งที่ไม่ฟรี** (ตรวจ 2026-12-11): ราคา / yield / ปริมาณซื้อขายของ FINRA TRACE (`api.finra.org`) → **401** ต้องมีบัญชี; rating รายตัวของ S&P ดึงฟรีด้วยเครื่องไม่ได้ (ดู §3.8) · AAPL ติด tag หุ้นกู้ใน 10-K แค่ 2 แถว (รวมยอด) — รายตัวมาจาก OpenFIGI โดยไม่มียอด ใช้ยอดรวมจาก Yahoo แทน
- **ก.ล.ต. ไทย หุ้นกู้** (ตรวจ 2026-12-11): `/api/sec/bond/*` (v1) เป็น stub ตอบ 500 · v2 ใช้ได้ แต่ส่ง `cursor` หน้าถัดไปแล้วได้ 400 "Invalid query parameters: cursor" — ได้แค่หน้าแรก
- **OpenAI ไม่เปิดเผยจำนวนผู้ใช้รายประเทศ และ Anthropic ไม่เปิดเผยจำนวนผู้ใช้หรือผู้จ่ายเงิน** (ตรวจ 2026-10-09) — ตัวเลขผู้ใช้สหรัฐและผู้ใช้ Claude Code ที่เห็นในเว็บรวมสถิติเป็นค่าประมาณจาก traffic ไม่มีต้นทาง ใช้ได้แค่ลำดับขนาด

---

## 7. เพิ่มแหล่งใหม่

เจอแหล่งใหม่ที่ฟรีและใช้ได้ → เพิ่มแถวใน §3 หรือ §4 พร้อม: base URL, ตัวอย่าง query ที่ยิงผ่านจริง, ข้อจำกัด (key / rate limit / ความถี่), วันที่ทดสอบ. แหล่งที่เลิกใช้ได้ → ย้ายไป §6 พร้อมเหตุผล อย่าลบเงียบ.
