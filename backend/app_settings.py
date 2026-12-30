"""
SETTINGS — which lines of backend/.env the page may show and change (Python: a file
edit behind a form, nothing to compute).

`GROUPS` and `KEYS` are the whole list: a name that is not here cannot be read or
written through the page. Left out on purpose, and to stay out:
  · where the data is and how machines share it (PORTFOLIO_DB, SYNC_*, OPLOG_*),
  · addresses requests and keys are sent to (*_URL, *_HOST), CORS, token folders,
  · how much is kept (OPTIONS_CHAIN_KEEP, SIP_ARCHIVE_DAYS, SIP_KEEP_DAYS): a smaller
    number deletes files,
  · what loosens a guard (ALLOW_DANGEROUS_OPS, NEWS_AI_READ_ANY_URL).

A key is write-only: the page learns whether one is set, never what it is.

`live` = read each time it is used, so a change counts at once. The others are read
when the backend starts: the change waits in the file and `pending` says so. A
variable set outside the file (config.ENV_OUTSIDE) outranks it and is `locked`.

`store` = a setting that already has a home of its own (the rebalance rules' row, where
ASK keeps conversations). It is read and written there, never copied into the file.

A new setting = one entry here + its line in .env.example.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, replace
from datetime import date

from fastapi import HTTPException

import config
import dev_status
import env_file

logger = logging.getLogger(__name__)

_OFF_WORDS = ("0", "off", "false", "no")
_KEY = re.compile(r"^[\x21-\x7e]{8,400}$")          # printable, no spaces or line breaks
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.^=-]{0,14}$")
MAX_SYMBOLS = 60


class SettingError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Setting:
    name: str
    label: str
    hint: str
    kind: str                                       # toggle · choice · number · symbols · date
    default: str
    options: tuple[tuple[str, str], ...] = ()       # (value, label); a toggle's are on, then off
    low: float = 0
    high: float = 0
    unit: str = ""
    live: bool = False
    decimals: int = 0
    head: str = ""                                  # the heading it stands under
    store: str = ""


@dataclass(frozen=True)
class Key:
    name: str
    label: str
    hint: str
    url: str
    live: bool = False


def _toggle(name: str, label: str, hint: str, on: str = "auto", off: str = "off",
            starts_on: bool = True, **kw) -> Setting:
    return Setting(name, label, hint, "toggle", on if starts_on else off, ((on, "เปิด"), (off, "ปิด")), **kw)


def _number(name: str, label: str, hint: str, default: str, low: float, high: float, unit: str, **kw) -> Setting:
    return Setting(name, label, hint, "number", default, low=low, high=high, unit=unit, **kw)


def _under(head: str, *settings: Setting) -> tuple[Setting, ...]:
    return tuple(replace(s, head=head) for s in settings)


def _span(seconds: int) -> str:
    if not seconds:
        return "ปิด"
    if seconds % 3600 == 0:
        return f"ทุก {seconds // 3600} ชั่วโมง"
    return f"ทุก {seconds // 60} นาที"


def _every(name: str, label: str, hint: str, default: int, steps: tuple[int, ...]) -> Setting:
    return Setting(name, label, hint, "choice", str(default), tuple((str(s), _span(s)) for s in (*steps, 0)))


_MIN, _HOUR = 60, 3600
_DEEPSEEK = (("deepseek-flash", "flash · ถูกและเร็ว"), ("deepseek-v4-pro", "v4-pro · แพงกว่าราว 4 เท่า"))

GROUPS: tuple[tuple[str, str, tuple[Setting, ...]], ...] = (
    ("ai", "AI", (
      *_under("สรุปและอ่านข่าว",
        _toggle("EARNINGS_BRIEF", "สรุปงบบริษัทเป็นไทย",
                "ให้ DeepSeek อ่านเอกสารงบที่บริษัทยื่น SEC แล้วสรุปลง CAL · ปิดแล้วสรุปเดิมยังอ่านได้", live=True),
        Setting("EARNINGS_BRIEF_MODEL", "โมเดลสรุปงบ", "ทดสอบคุณภาพไว้กับ flash เท่านั้น",
                "choice", "deepseek-flash", _DEEPSEEK, live=True),
        _toggle("MACRO_THEMES", "ธีมข่าวมหภาครายสัปดาห์",
                "ให้ DeepSeek ตั้งธีมจากพาดหัวข่าว 7 วันล่าสุด (NEWS → MACRO)"),
        Setting("MACRO_THEMES_MODEL", "โมเดลตั้งธีมข่าว", "v4-pro ให้คำค้นที่สะอาดกว่า",
                "choice", "deepseek-flash", _DEEPSEEK, live=True),
        _toggle("MACRO_THEMES_THINKING", "ให้โมเดลคิดก่อนตั้งธีม",
                "ปิดแล้วถูกลง แต่ตอนวัดผลหาธีมใหม่ไม่เจอ", on="on", live=True),
        Setting("TONE_MODEL", "ตัวอ่านโทนข่าว ▲/▼", "llm-entity อ่านแยกรายหุ้นและใช้ DeepSeek",
                "choice", "lm-moves", (("lm-moves", "คำศัพท์ · ฟรี"), ("llm-entity", "DeepSeek · รายหุ้น")), live=True),
        Setting("TONE_LLM_MODEL", "โมเดลอ่านโทนข่าว", "ใช้เมื่อเลือก DeepSeek ด้านบน · เปลี่ยนแล้วเริ่มอ่านใหม่ทุกข่าว",
                "choice", "deepseek-flash", _DEEPSEEK, live=True),
        _toggle("TONE_LLM_THINKING", "ให้โมเดลคิดก่อนอ่านโทน", "ช้าและแพงกว่า", on="on", starts_on=False, live=True),
      ),
      *_under("ASK",
        _toggle("NEWS_AI_WEB_SEARCH", "ASK ค้นเว็บและข่าวได้", "ปิด = ตอบจากข้อมูลใน ceres เท่านั้น",
                on="1", off="0", live=True),
        _toggle("NEWS_AI_READER", "ASK เปิดหน้า JavaScript และ PDF ได้",
                "ส่งลิงก์ไปให้ Jina Reader อ่านแทน", on="1", off="0", live=True),
        _number("NEWS_AI_MAX_TOKENS", "ความยาวคำตอบสูงสุดของ ASK", "เพิ่มเมื่อคำตอบถูกตัดกลางทาง",
                "8000", 1000, 64000, "token", live=True),
        _number("NEWS_AI_TOOL_BUDGET", "ข้อมูลที่ ASK อ่านได้ต่อคำถาม", "มากขึ้นตอบได้ลึกขึ้น แต่เสียค่า token มากขึ้น",
                "100000", 10_000, 500_000, "ตัวอักษร", live=True),
        Setting("ASK_SESSIONS_STORE", "ที่เก็บบทสนทนา ASK", "ย้ายแล้วบทสนทนาเดิมยังอยู่ที่เดิม ไม่ได้ย้ายตาม",
                "choice", "auto", (("auto", "อัตโนมัติ"), ("drive", "Google Drive"), ("local", "เครื่องนี้"),
                                   ("off", "ไม่เก็บ")), live=True, store="ask"),
      ),
    )),
    ("risk", "กติกาความเสี่ยง", (
      *_under("เพดานของพอร์ต",
        _number("GUARD_MAX_WEIGHT_PCT", "หุ้น 1 ตัวไม่เกิน", "ของเงินในหุ้น · option เทียบกับ NAV", "10", 1, 100, "%", decimals=1),
        _number("GUARD_MAX_SECTOR_PCT", "1 sector ไม่เกิน", "ของเงินในหุ้น", "25", 1, 100, "%", decimals=1),
        _number("GUARD_DAY_LOSS_PCT", "ขาดทุนต่อวันไม่เกิน", "เกินแล้วขึ้นไฟแดง ไม่เปิดไม้ใหม่วันนั้น", "2", 0.5, 50, "%", decimals=1),
        _number("GUARD_DD_HALF_PCT", "NAV ลงจากจุดสูงสุด → ลดไม้ครึ่งหนึ่ง", "", "5", 1, 90, "%", decimals=1),
        _number("GUARD_DD_STOP_PCT", "NAV ลงจากจุดสูงสุด → หยุดเปิดไม้", "", "10", 1, 90, "%", decimals=1),
        _number("GUARD_LOSS_STREAK", "ขาดทุนติดกัน → ลดไม้ครึ่งหนึ่ง", "", "4", 1, 50, "ไม้"),
      ),
      *_under("จุด stop · เปลี่ยนแล้ว stop ของหุ้นที่ถืออยู่คำนวณใหม่ด้วย ยกเว้นตัวที่ตั้งเอง",
        _number("GUARD_STOP_ATR", "ระยะ stop", "เท่าของความผันผวนต่อวัน (ATR 14 วัน) ณ วันซื้อ", "2", 0.5, 10, "× ATR", decimals=1),
        _number("GUARD_STOP_MIN_PCT", "ห่างจากราคาซื้ออย่างน้อย", "", "5", 0.5, 90, "%", decimals=1),
        _number("GUARD_STOP_MAX_PCT", "ห่างจากราคาซื้อไม่เกิน", "", "12", 1, 95, "%", decimals=1),
        _number("GUARD_STOP_DEFAULT_PCT", "เมื่อไม่มีประวัติราคา", "", "8", 0.5, 90, "%", decimals=1),
      ),
      *_under("เวลาถือ",
        _number("GUARD_TIME_STOP_DAYS", "ถือนานแล้วไม่ไปไหน", "เตือนเมื่อถือครบเท่านี้", "28", 1, 1000, "วัน"),
        _number("GUARD_TIME_STOP_GAIN_PCT", "ไม่ไปไหน = กำไรน้อยกว่า", "", "2", 0.5, 100, "%", decimals=1),
        _number("GUARD_OPTION_EXPIRY_DAYS", "option ใกล้หมดอายุ", "เตือนเมื่อเหลือเท่านี้", "21", 1, 365, "วัน"),
        _number("GUARD_HOLD_REVIEW_DAYS", "กด HOLD แล้วกลับมาถามอีก", "", "14", 1, 365, "วัน"),
      ),
      *_under("ขนาดไม้ · ส่วนของ NAV",
        _number("GUARD_SIZE_S_PCT", "ไม้ S", "CHECK ใช้ขนาดนี้คิดน้ำหนักหลังซื้อ", "3", 0.1, 100, "%", decimals=1),
        _number("GUARD_SIZE_M_PCT", "ไม้ M", "", "6", 0.1, 100, "%", decimals=1),
        _number("GUARD_SIZE_L_PCT", "ไม้ L", "", "10", 0.1, 100, "%", decimals=1),
      ),
      *_under("CHECK ก่อนซื้อ",
        _number("CHECK_EARNINGS_DAYS", "เตือนเมื่อใกล้วันงบ", "", "5", 1, 60, "วัน"),
        _number("CHECK_MACRO_DAYS", "เตือนเมื่อใกล้ตัวเลขมหภาคสำคัญ", "", "3", 1, 30, "วัน"),
      ),
      *_under("หุ้นที่โตเกินสัดส่วน · เตือนให้ขายทำกำไรเมื่อครบทุกข้อ",
        *(replace(s, live=True, store="rebalance") for s in (
            _number("REBALANCE_MIN_GAIN_PCT", "กำไรอย่างน้อย", "", "20", 1, 1000, "%", decimals=1),
            _number("REBALANCE_BAND_ABS_PP", "เกินเป้าหมาย", "ใช้ค่าที่ถึงก่อนระหว่างข้อนี้กับข้อถัดไป", "5", 0.5, 100, "จุด %", decimals=1),
            _number("REBALANCE_BAND_REL_PCT", "หรือเกินเป้าหมายคิดเป็นสัดส่วน", "ของเป้าหมายตัวนั้น", "25", 1, 500, "%", decimals=1),
            Setting("REBALANCE_REBAL_TO", "ขายกลับไปถึง", "", "choice", "half",
                    (("half", "ครึ่งทาง"), ("band", "ขอบเพดาน"), ("target", "เป้าหมาย"))),
            _number("REBALANCE_MIN_HOLD_DAYS", "ถือมาแล้วอย่างน้อย", "", "30", 0, 1000, "วัน"),
            _number("REBALANCE_MIN_GAP_DAYS", "เว้นจากการขายครั้งก่อน", "", "30", 0, 1000, "วัน"),
            _number("REBALANCE_EARN_BEFORE_DAYS", "งดขายก่อนวันงบ", "", "3", 0, 60, "วัน"),
            _number("REBALANCE_EARN_AFTER_DAYS", "งดขายหลังวันงบ", "", "5", 0, 60, "วัน"),
        )),
      ),
    )),
    ("alerts", "แจ้งเตือน", (
        _every("ALERT_SCAN_INTERVAL", "กฎแจ้งเตือนราคา", "ตรวจกฎที่ตั้งไว้เอง", 15 * _MIN,
               (5 * _MIN, 15 * _MIN, 30 * _MIN, _HOUR)),
        _every("TRADE_GUARD_SCAN_INTERVAL", "TRADE GUARD", "จุด stop และเพดานขาดทุน · ปิดแล้วจะไม่เตือนเลย",
               15 * _MIN, (5 * _MIN, 15 * _MIN, 30 * _MIN, _HOUR)),
        _every("MARGIN_SCAN_INTERVAL", "Margin", "ระยะห่างจากการถูกบังคับขาย · ปิดแล้วจะไม่เตือนเลย",
               5 * _MIN, (5 * _MIN, 15 * _MIN, 30 * _MIN)),
        _every("CALENDAR_SCAN_INTERVAL", "ปฏิทิน เงินกู้ และ Google Calendar",
               "ปิดแล้ว Google Calendar จะไม่อัปเดตเองด้วย", 30 * _MIN, (15 * _MIN, 30 * _MIN, _HOUR)),
        _every("WEBULL_SCAN_INTERVAL", "Webull ใกล้หมดอายุ", "token และสิทธิ์ดูราคา", 30 * _MIN,
               (30 * _MIN, _HOUR, 6 * _HOUR)),
        _every("SYSTEM_STATUS_INTERVAL", "ระบบมีปัญหา", "ราคาไม่มา sync ค้าง หรือโปรแกรม error (เด้งที่ tray)",
               _MIN, (_MIN, 5 * _MIN, 15 * _MIN)),
        Setting("WEBULL_SUBSCRIPTION_ENDS", "วันที่สิทธิ์ราคา Webull หมด",
                "ดูจากเว็บ Webull → Advanced Quotes → OpenAPI", "date", ""),
    )),
    ("google", "Google Calendar", (
        _number("GCAL_SYNC_DAYS", "ส่งล่วงหน้า", "ย้อนหลัง 7 วันเสมอ", "120", 7, 390, "วัน", live=True),
    )),
    ("background", "เก็บข้อมูล", (
      *_under("พอร์ต",
        _every("DIVIDEND_AUTO_INTERVAL", "ลงบันทึกปันผลเอง", "หุ้นที่ถืออยู่ในวัน XD", 6 * _HOUR,
               (_HOUR, 6 * _HOUR, 24 * _HOUR)),
        _number("DIVIDEND_AUTO_LOOKBACK_DAYS", "ปันผลที่ลืมลง ย้อนดูถึง", "", "60", 7, 730, "วัน", live=True),
        _toggle("FACT_SHEET_AUTO", "Fact sheet รายเดือน", "สร้าง PDF ของสิ้นเดือนก่อน", on="1", off="0"),
      ),
      *_under("หุ้นและข่าว",
        Setting("RS_RATING", "คำนวณ RS Rating หลังตลาดปิด", "ราว 500 คำขอ Yahoo ต่อวันต่อตลาด",
                "choice", "auto", (("auto", "เปิด"), ("never", "อ่านจากเครื่องอื่น"), ("off", "ปิด"))),
        Setting("RS_RATING_AFTER_ET", "เริ่มคำนวณ RS ของสหรัฐ", "เวลานิวยอร์ก หลังตลาดปิด 16:00", "choice", "17:00",
                tuple((t, f"{t} น.") for t in ("16:30", "17:00", "18:00", "20:00")), live=True),
        _toggle("NEWS_ARCHIVE", "เก็บพาดหัวข่าว", "ธีมข่าวใช้ข้อมูลนี้ · วันที่ไม่ได้เก็บดึงย้อนหลังไม่ได้"),
        _every("NEWS_ARCHIVE_INTERVAL", "ดึงข่าวมาเก็บ", "ปิด = เก็บเฉพาะตอนเปิดหน้า NEWS", 15 * _MIN,
               (15 * _MIN, 30 * _MIN, _HOUR)),
        _toggle("SYMBOL_LISTING", "รายชื่อหุ้นในช่องค้นหา", "ปิด = ถาม Yahoo ทุกครั้ง ช้ากว่า"),
      ),
      *_under("ความเสี่ยงและ options",
        _every("TAIL_SNAPSHOT_INTERVAL", "เก็บระดับความเสี่ยง TAIL", "วันที่ไม่ได้เก็บดึงย้อนหลังไม่ได้",
               _HOUR, (30 * _MIN, _HOUR, 3 * _HOUR)),
        _every("IV_SNAPSHOT_INTERVAL", "เก็บ IV รายวัน", "วันที่ไม่ได้เก็บดึงย้อนหลังไม่ได้", 3 * _HOUR,
               (_HOUR, 3 * _HOUR, 6 * _HOUR)),
        Setting("IV_SNAPSHOT_SYMBOLS", "เก็บ IV เฉพาะหุ้น", "เว้นว่าง = ทุกตัวใน WATCHLIST · ใส่แล้วเก็บเฉพาะที่ใส่",
                "symbols", "", live=True),
        _every("OI_SNAPSHOT_INTERVAL", "เก็บ open interest", "OPT → GEX ใช้ตอนตลาดสหรัฐปิด", 20 * _MIN,
               (20 * _MIN, 30 * _MIN, _HOUR)),
        Setting("OI_SNAPSHOT_SYMBOLS", "หุ้นที่เก็บ open interest เพิ่ม",
                "นอกจากตัวที่เคยเปิดใน GEX · คั่นด้วย ,", "symbols", "", live=True),
        Setting("OPTIONS_CHAIN_STORE", "เก็บ option chain ทุกวัน", "ใช้แทนตอน Yahoo ไม่มีราคา", "choice", "auto",
                (("auto", "เปิด"), ("read", "อ่านอย่างเดียว"), ("off", "ปิด"))),
        Setting("OPTIONS_CHAIN_SAMPLES", "หุ้นที่เก็บ option chain ตอนเปิดตลาดและกลางวันด้วย", "ใช้ตรวจสดว่าหน้า OPT ยังถูก",
                "symbols", "SPY,NVDA,BULL", live=True),
        Setting("SIP_ARCHIVE", "เก็บ order flow ของ WATCHLIST", "OPT → TAPE ใช้ · ต้องมี key ของ Alpaca",
                "choice", "auto", (("auto", "เปิด"), ("read", "อ่านอย่างเดียว"), ("off", "ปิด"))),
        Setting("SIP_ARCHIVE_SYMBOLS", "หุ้นที่เก็บ order flow เพิ่ม", "นอกจาก WATCHLIST · คั่นด้วย ,",
                "symbols", "", live=True),
        _toggle("TAPE_DRIVE", "อ่าน order flow เก่าจาก Webull", "วันที่บันทึกไว้ก่อน 24 ธ.ค. 2026", live=True),
      ),
    )),
    ("data", "แหล่งข้อมูล", (
        Setting("ALPACA_DATA_PLAN", "แผน Alpaca", "plus ต้องสมัครแบบเสียเงินก่อน ไม่อย่างนั้นข้อมูลจะไม่มา",
                "choice", "basic", (("basic", "basic · ช้า 15 นาที"), ("plus", "plus · real-time"))),
        Setting("ALPACA_STREAM_FEED", "Order flow สดบนกราฟ", "ปิด = ดึงเป็นรอบแทน", "choice", "auto",
                (("auto", "ตามแผน"), ("off", "ปิด"))),
        _number("ALPACA_CALLS_PER_MIN", "เพดานเรียก Alpaca", "เว้นว่าง = ตามแผน (basic 180 · plus 2,000)", "", 10, 10_000,
                "ครั้ง/นาที"),
        _number("FISCAL_AI_DAILY_LIMIT", "เพดานเรียก Fiscal.ai", "ไม่ควรเกินแผนที่สมัครไว้", "250", 1, 100_000, "ครั้ง/วัน"),
        _toggle("WEBULL_TOKEN_SHARE", "ใช้ token Webull ร่วมกันทุกเครื่อง", "เก็บแบบเข้ารหัสไว้ใน Google Drive ของพอร์ต",
                on="on", live=True),
    )),
    ("advanced", "ขั้นสูง", (
        _number("YAHOO_MAX_CONCURRENT", "ถาม Yahoo พร้อมกัน", "มากไปโดน Yahoo จำกัด ทั้งแอปจะช้า", "6", 1, 12, "คำขอ"),
        _number("OI_FETCH_WORKERS", "อ่าน option chain พร้อมกัน", "ตอนเก็บ open interest", "10", 1, 20, "ชุด", live=True),
        _number("QUOTE_STREAM_MAX_SYMBOLS", "หุ้นที่รับราคาสดพร้อมกัน", "ตัวที่เกินจะอัปเดตเป็นรอบแทน", "900", 90, 900, "ตัว"),
        Setting("FEED_ENGINE", "ตัวดึงข่าว", "Python ใช้เมื่อตัวหลักมีปัญหา", "choice", "auto",
                (("auto", "อัตโนมัติ"), ("python", "Python")), live=True),
        _toggle("ACCESS_LOG", "บันทึกทุกคำขอใน backend.log", "ปิด = บันทึกเฉพาะที่ผิดพลาด", on="all", starts_on=False, live=True),
        _number("LATENCY_SLOW_MS", "นับว่าช้าเมื่อเกิน", "ใน logs/latency.jsonl", "200", 20, 10_000, "ms"),
    )),
)

KEYS: tuple[Key, ...] = (
    Key("FRED_API_KEY", "FRED", "ข้อมูลมหภาค ดอกเบี้ย เครดิต — จำเป็น",
        "https://fred.stlouisfed.org/docs/api/api_key.html"),
    Key("DEEPSEEK_API_KEY", "DeepSeek", "ASK สรุปงบ ธีมข่าว", "https://platform.deepseek.com/api_keys", live=True),
    Key("TAVILY_API_KEY", "Tavily", "ASK ค้นเว็บ", "https://app.tavily.com", live=True),
    Key("BRAVE_API_KEY", "Brave Search", "ASK ค้นเว็บ ตัวสำรอง", "https://api-dashboard.search.brave.com", live=True),
    Key("ANTHROPIC_API_KEY", "Anthropic", "ASK · เลือกรุ่นที่ ASK → MODEL", "https://console.anthropic.com/settings/keys", live=True),
    Key("OPENAI_API_KEY", "OpenAI", "ASK", "https://platform.openai.com/api-keys", live=True),
    Key("GEMINI_API_KEY", "Gemini", "ASK", "https://aistudio.google.com/apikey", live=True),
    Key("OPENROUTER_API_KEY", "OpenRouter", "ASK", "https://openrouter.ai/keys", live=True),
    Key("GROQ_API_KEY", "Groq", "ASK", "https://console.groq.com/keys", live=True),
    Key("ALPACA_API_KEY_ID", "Alpaca · key", "order flow หุ้นสหรัฐ", "https://app.alpaca.markets"),
    Key("ALPACA_API_SECRET_KEY", "Alpaca · secret", "คู่กับ key ด้านบน", "https://app.alpaca.markets"),
    Key("WEBULL_APP_KEY", "Webull · key", "MKT → DEPTH", "https://www.webull.co.th"),
    Key("WEBULL_APP_SECRET", "Webull · secret", "ต้องเหมือนกันทุกเครื่อง · เปลี่ยนแล้วต้องขอ token ใหม่",
        "https://www.webull.co.th"),
    Key("GOOGLE_CALENDAR_CLIENT_ID", "Google Calendar · client id", "CAL → GOOGLE",
        "https://console.cloud.google.com", live=True),
    Key("GOOGLE_CALENDAR_CLIENT_SECRET", "Google Calendar · secret", "เปลี่ยนแล้วต้องกด CONNECT ใหม่",
        "https://console.cloud.google.com", live=True),
    Key("EIA_API_KEY", "EIA", "สต็อกน้ำมันใน TAIL", "https://www.eia.gov/opendata/register.php", live=True),
    Key("FISCAL_AI_API_KEY", "Fiscal.ai", "งบการเงิน แหล่งที่สอง", "https://docs.fiscal.ai/docs/guides/free-trial"),
    Key("ALPHA_VANTAGE_API_KEY", "Alpha Vantage", "ราคาหุ้นสำรอง", "https://www.alphavantage.co/support/#api-key"),
    Key("BOT_IR_TOKEN", "ธปท. · ดอกเบี้ย", "", "https://apportal.bot.or.th/"),
    Key("BOT_FX_TOKEN", "ธปท. · อัตราแลกเปลี่ยน", "", "https://apportal.bot.or.th/"),
    Key("BOT_STATS_TOKEN", "ธปท. · สถิติ", "", "https://apportal.bot.or.th/"),
    Key("BOT_API_TOKEN", "ธปท. · ประมูลพันธบัตร", "", "https://apportal.bot.or.th/"),
    Key("SEC2_API_KEY", "ก.ล.ต.", "กองทุน ตราสารหนี้ One Report", "https://secopendata.sec.or.th/"),
    Key("BINANCE_API_KEY", "Binance", "order footprint คริปโต · ใช้ key แบบอ่านอย่างเดียว",
        "https://www.binance.com/en/my/settings/api-management"),
)

_SETTINGS = {s.name: s for _, _, group in GROUPS for s in group}
_KEYS = {k.name: k for k in KEYS}

# The first of each pair must stay the smaller: a half-size line past the stop line never speaks.
_ORDER = (("GUARD_DD_HALF_PCT", "GUARD_DD_STOP_PCT"), ("GUARD_STOP_MIN_PCT", "GUARD_STOP_MAX_PCT"),
          ("GUARD_SIZE_S_PCT", "GUARD_SIZE_M_PCT"), ("GUARD_SIZE_M_PCT", "GUARD_SIZE_L_PCT"))


# ── Settings that live elsewhere ─────────────────────────────────────────────
# Imported when used: both modules import half the backend.

def _field(name: str) -> str:
    return name.removeprefix("REBALANCE_").lower()


def _stored() -> dict[str, str]:
    """What the settings with a `store` are now."""
    import ask_sessions
    from routers import risk

    rules = risk._rebalance_rules().as_dict()
    out = {s.name: _plain(rules[_field(s.name)]) for s in _SETTINGS.values() if s.store == "rebalance"}
    return {**out, "ASK_SESSIONS_STORE": ask_sessions.resolve()["choice"]}


def _store(s: Setting, value: str) -> None:
    import ask_sessions
    from routers import risk

    try:
        if s.store == "ask":
            ask_sessions.configure(value, None)
        else:
            risk.put_rebalance_rules(risk.RebalanceRulesIn(**{_field(s.name): value}))
    except HTTPException as exc:
        raise SettingError(422, f"{s.label}: {exc.detail}") from exc


def _plain(value: object) -> str:
    """20.0 → "20", 2.5 → "2.5", "half" → "half"."""
    return str(int(value)) if isinstance(value, float) and value == int(value) else str(value)


def _locked(name: str) -> bool:
    return bool(name in config.ENV_OUTSIDE and os.getenv(name))


def _shown(s: Setting, raw: str | None) -> str:
    """A stored value as one of the setting's own ("false" is a toggle's off). What the
    page does not know is passed through, so it is seen rather than hidden."""
    value = (raw or "").strip()
    if not value:
        return s.default
    if s.kind == "toggle":
        on, off = s.options[0][0], s.options[1][0]
        return off if value.lower() in _OFF_WORDS else on
    if s.kind == "choice":
        return next((v for v, _ in s.options if v == value.lower()), value)
    return value


def _view(s: Setting, in_file: dict[str, str], stored: dict[str, str]) -> dict:
    now = stored[s.name] if s.store else _shown(s, os.getenv(s.name))
    locked = _locked(s.name)
    value = now if locked or s.store else _shown(s, in_file.get(s.name))
    return {
        "name": s.name, "label": s.label, "hint": s.hint, "kind": s.kind,
        "value": value, "default": s.default,
        "options": [{"value": v, "label": label} for v, label in s.options],
        "low": s.low, "high": s.high, "decimals": s.decimals, "unit": s.unit, "head": s.head,
        "locked": locked, "pending": value != now,
    }


def _key_view(k: Key, in_file: dict[str, str]) -> dict:
    now, locked = (os.getenv(k.name) or "").strip(), _locked(k.name)
    stored = now if locked else in_file.get(k.name, "").strip()
    return {"name": k.name, "label": k.label, "hint": k.hint, "url": k.url,
            "is_set": bool(stored), "locked": locked, "pending": stored != now}


def view() -> dict:
    in_file, stored = env_file.read(), _stored()
    groups = [{"id": gid, "title": title, "settings": [_view(s, in_file, stored) for s in group]}
              for gid, title, group in GROUPS]
    keys = [_key_view(k, in_file) for k in KEYS]
    return {
        "groups": groups, "keys": keys,
        "pending": sum(x["pending"] for x in [*keys, *(s for g in groups for s in g["settings"])]),
        "restart": "reload" if dev_status.reload_mode() else "launcher" if dev_status.supervised() else None,
        "started_at": dev_status.STARTED_AT,
    }


def checked(s: Setting, value: str) -> str:
    """The value as it goes into the file; SettingError says what is wrong with it."""
    value = value.strip()
    if s.kind in ("toggle", "choice"):
        if value not in [v for v, _ in s.options]:
            raise SettingError(422, f"{s.label}: เลือกได้เฉพาะ {', '.join(label for _, label in s.options)}")
    elif s.kind == "number":
        if not value and not s.default:
            return ""                               # blank = let the code decide
        shape = r"[0-9]{1,9}" + (rf"(\.[0-9]{{1,{s.decimals}}})?" if s.decimals else "")
        if not re.fullmatch(shape, value) or not s.low <= float(value) <= s.high:
            kind = f"ตัวเลข ทศนิยมไม่เกิน {s.decimals} ตำแหน่ง" if s.decimals else "จำนวนเต็ม"
            raise SettingError(422, f"{s.label}: ใส่{kind} {_plain(float(s.low))} ถึง {s.high:,}")
        value = _plain(float(value))
    elif s.kind == "symbols":
        symbols = list(dict.fromkeys(x.upper() for x in re.split(r"[\s,]+", value) if x))
        bad = [x for x in symbols if not _SYMBOL.match(x)]
        if bad:
            raise SettingError(422, f"{s.label}: อ่านชื่อหุ้นไม่ออก — {', '.join(bad)[:80]}")
        if len(symbols) > MAX_SYMBOLS:
            raise SettingError(422, f"{s.label}: ใส่ได้ไม่เกิน {MAX_SYMBOLS} ตัว")
        value = ",".join(symbols)
    elif s.kind == "date" and value:
        try:
            value = date.fromisoformat(value).isoformat()
        except ValueError:
            raise SettingError(422, f"{s.label}: วันที่ไม่ถูกต้อง") from None
    return value


def _in_order(s: Setting, value: str) -> None:
    """422 when `value` would put a limit on the wrong side of the one it is paired with."""
    in_file = env_file.read()
    for small, big in _ORDER:
        if s.name not in (small, big):
            continue
        other = _SETTINGS[big if s.name == small else small]
        limit = _shown(other, os.getenv(other.name) if _locked(other.name) else in_file.get(other.name))
        try:
            fits = float(value) < float(limit) if s.name == small else float(value) > float(limit)
        except ValueError:                          # the other one was typed by hand and is no number
            continue
        if not fits:
            raise SettingError(422, f"{s.label}: ต้อง{'น้อย' if s.name == small else 'มาก'}กว่า “{other.label}” ({limit}%)")


def save(name: str, value: str) -> dict:
    """Write one setting or key, and answer with the whole page as it now stands."""
    item = _SETTINGS.get(name) or _KEYS.get(name)
    if item is None:
        raise SettingError(404, "ไม่มีการตั้งค่านี้")
    if _locked(name):
        raise SettingError(409, f"{item.label}: ตั้งไว้ในตัวแปรของเครื่อง ซึ่งมาก่อนไฟล์ — แก้ที่นั่น")
    if isinstance(item, Setting):
        value = checked(item, value)
        _in_order(item, value)
        if item.store:
            _store(item, value)
        else:
            env_file.write({name: value}, live=item.live)
        logger.info("settings: %s=%s", name, value)
    else:
        value = value.strip()
        # A quote or ${…} would be read back as something else than what was typed.
        if not _KEY.match(value) or any(c in value for c in "'\"`") or "${" in value:
            raise SettingError(422, f"{item.label}: key ต้องยาว 8–400 ตัวอักษร ไม่มีช่องว่างหรือเครื่องหมายคำพูด")
        env_file.write({name: value}, live=item.live)
        logger.info("settings: %s replaced", name)       # never the key
    return view()
