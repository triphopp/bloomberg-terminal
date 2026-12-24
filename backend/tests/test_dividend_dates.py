"""Pay dates as announced (dividend_dates.py): reading SETTRADE's page, the choice of
source, and that a failure is kept off the network and never becomes a guess."""
import pytest

import dividend_dates as dd
from persist_cache import PersistentStore

SOURCE = dd._source     # before conftest closes it
YAHOO = dd._from_yahoo_calendar

ROW = ('{{currency:c,symbol:{sym},name:h,caType:{ca},recordDate:"2026-05-25T00:00:00+07:00",remark:a,'
       'paymentDate:{pay},dividend:{div},ratio:a,dividendType:w,xdate:{xd},xSession:h}}')


def page(*rows: str) -> str:
    names = "a,c,n,s,h,w,p1,x1,d1,g"
    values = ('null,"Baht","XD","DMT","","a, \\"b\\" (c)","2026-06-11T00:00:00+07:00",'
              '"2026-05-22T00:00:00+07:00",.223,"XM"')
    return (f'<script>window.__NUXT__=(function({names}){{return {{state:{{x:[],benefits:[{",".join(rows)}]}}}}}}'
            f'({values}));</script>')


def test_reads_values_through_the_payload_arguments():
    html = page(ROW.format(sym="s", ca="n", pay="p1", div="d1", xd="x1"),
                ROW.format(sym="s", ca="n", pay="a", div="1", xd='"2027-01-05T00:00:00+07:00"'),
                ROW.format(sym="s", ca="g", pay="a", div="a", xd='"2026-03-05T00:00:00+07:00"'),      # a meeting
                ROW.format(sym='"PTT"', ca="n", pay="p1", div="2", xd='"2026-04-01T00:00:00+07:00"'))  # another share
    assert dd.parse_settrade(html, "DMT") == [
        {"ex_date": "2026-05-22", "pay_date": "2026-06-11", "amount": 0.223},
        {"ex_date": "2027-01-05", "pay_date": None, "amount": 1.0},      # declared, day not set
    ]


def test_a_share_without_dividends_is_empty_but_a_changed_page_is_an_error():
    assert dd.parse_settrade(page(), "DMT") == []
    with pytest.raises(ValueError):
        dd.parse_settrade("<html>Request unsuccessful</html>", "DMT")
    with pytest.raises(ValueError):
        dd.parse_settrade(page().replace("benefits:", "rights:"), "DMT")


def test_source_by_market(monkeypatch):
    import alpaca_client
    monkeypatch.setattr(alpaca_client, "configured", lambda: True)
    assert SOURCE("DMT.BK")[0] == "SETTRADE"
    assert SOURCE("MSFT")[0] == SOURCE("BRK-B")[0] == "Alpaca"
    assert SOURCE("7203.T") is None and SOURCE("BTC-USD") is None
    monkeypatch.setattr(alpaca_client, "configured", lambda: False)
    assert SOURCE("MSFT") is None


@pytest.fixture()
def pulls(monkeypatch):
    monkeypatch.setattr(dd, "_store", PersistentStore(None, max_age=dd.KEEP_S))
    calls, answer = [], {}

    def fetch(symbol):
        calls.append(symbol)
        if isinstance(answer["is"], Exception):
            raise answer["is"]
        return answer["is"]

    monkeypatch.setattr(dd, "_source", lambda s: ("SETTRADE", fetch))
    return calls, answer


def test_pay_date_matches_the_xd_and_is_asked_once(pulls):
    calls, answer = pulls
    answer["is"] = [{"ex_date": "2026-05-22", "pay_date": "2026-06-11", "amount": 0.223},
                    {"ex_date": "2026-11-25", "pay_date": None, "amount": 0.223}]
    assert dd.pay_date("DMT.BK", "2026-05-22") == ("2026-06-11", "SETTRADE")
    assert dd.pay_date("DMT.BK", "2026-05-25") == ("2026-06-11", "SETTRADE")   # the record date typed as XD
    assert dd.pay_date("DMT.BK", "2026-08-21") == (None, None)
    assert dd.pay_date("DMT.BK", "2026-11-25") == (None, None)
    assert calls == ["DMT.BK"]


def test_a_failed_pull_keeps_the_last_answer_and_is_not_repeated(pulls):
    calls, answer = pulls
    answer["is"] = [{"ex_date": "2026-05-22", "pay_date": "2026-06-11", "amount": 0.223}]
    dd.events("DMT.BK")
    dd._store.put("DMT.BK", {**dd._store.get("DMT.BK"), "tried": 0})
    answer["is"] = RuntimeError("403")
    for _ in range(3):
        assert dd.pay_date("DMT.BK", "2026-05-22")[0] == "2026-06-11"
        assert dd.events("NEW.BK") == ([], "SETTRADE")
    assert calls == ["DMT.BK", "DMT.BK", "NEW.BK"]


def test_yahoo_calendar_pairing_an_xd_with_the_next_payment_is_refused(monkeypatch):
    """MU 2026-12-23: Yahoo gave XD 2026-10-14 with 2027-01-13; it paid on 10-29."""
    from datetime import date
    from types import SimpleNamespace

    from sources import market_data
    cal = {"Ex-Dividend Date": date(2026, 10, 14), "Dividend Date": date(2027, 1, 13)}
    monkeypatch.setattr(market_data, "get_ticker", lambda s: SimpleNamespace(calendar=cal))
    assert YAHOO("MU", "2026-10-14") is None
    cal["Dividend Date"] = date(2026, 10, 29)
    assert YAHOO("MU", "2026-10-14") == "2026-10-29"
    assert YAHOO("MU", "2026-07-06") is None
