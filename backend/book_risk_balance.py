"""What to trade so that every part of the open book carries its share of the risk
(/risk/balance), and the older equal-risk weights beside the ones held (/risk/risk-parity).

The arithmetic is risk_balance.py, which knows no book; the targets are the user's, saved by
book_risk_budget.py. Stock positions only: a rebalance trades the holdings, not what the
options stand for.

Python: SQLite and price reads around a small matrix; moved from routers/risk.py
(2026-12-30) and cut into steps, same figures — to a kernel when one of them is next changed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from fastapi import HTTPException

import account_scope
import book_monte_carlo
import book_risk_budget
import price_frames
import risk_balance
import risk_inputs
from analytics import var_stats
from cache import TTLCache
from db import get_db
from portfolio_currency import convert_amount, report_currency, trade_currency

LEVELS = ("symbol", "sector", "thesis", "account")
_cache: TTLCache = TTLCache(ttl=300, maxsize=64)

Unit = tuple[str, str]       # (account, market symbol); account "" = the holding over every account


# ── Balance: the plans ───────────────────────────────────────────────────────

@dataclass
class _Held:
    """The open stock lots added up per unit, and what is known of each symbol."""
    value: dict[Unit, float] = field(default_factory=dict)
    label: dict[str, str] = field(default_factory=dict)
    ccy: dict[str, str] = field(default_factory=dict)
    price: dict[str, float] = field(default_factory=dict)
    sector: dict[str, str] = field(default_factory=dict)
    account: dict[str, str] = field(default_factory=dict)      # id → name
    lots: dict[str, list[tuple[str, str, float]]] = field(default_factory=dict)


def _held(scope: Optional[str], base: str, per_account: bool) -> _Held:
    out = _Held()
    for pos in risk_inputs.open_positions_priced(scope):
        sym = risk_inputs.position_yf_symbol(pos)
        px = pos.get("current_price") or pos.get("price_entry")
        if not sym or not px:
            continue
        v = convert_amount(float(px) * float(pos.get("volume", 0)), trade_currency(pos), base)
        if not v or v <= 0:
            continue
        acct = str(pos["account_id"])
        unit = (acct if per_account else "", sym)
        out.value[unit] = out.value.get(unit, 0.0) + v
        out.label[sym] = pos["symbol"]
        out.ccy.setdefault(sym, trade_currency(pos))
        out.price[sym] = float(px)
        out.account.setdefault(acct, str(pos.get("acc_name") or acct))
        if str(pos.get("sector") or "").strip():
            out.sector.setdefault(sym, str(pos["sector"]).strip())
        out.lots.setdefault(sym, []).append((str(pos.get("id") or ""), str(pos["symbol"]), v))
    return out


def _groups_of(level: str, units: list[Unit], held: _Held) -> tuple[list[str], dict[str, str]]:
    """(the group each unit belongs to, what each group is called)."""
    if level == "symbol":
        return [s for _, s in units], {s: held.label[s] for _, s in units}
    if level == "sector":
        group = [held.sector.get(s) or "Other" for _, s in units]
        return group, {g: g for g in group}
    if level == "thesis":
        theses = book_risk_budget.theses_of([s for _, s in units], held.lots, held.label)
        return [theses[s][0] for _, s in units], {theses[s][0]: theses[s][1] for _, s in units}
    return [a for a, _ in units], {a: held.account.get(a, a) for a, _ in units}


@dataclass(frozen=True)
class _Study:
    """The book as the plans see it: what is held, how it moves, who should carry what."""
    base: str
    held: _Held
    units: list[Unit]
    v0: np.ndarray                   # value of each unit now
    cov: np.ndarray
    group: list[str]                 # of each unit
    g_label: dict[str, str]
    shares: np.ndarray               # of the risk, wanted from each unit
    g_share: dict[str, float]        # … and from each group
    g_source: dict[str, str]
    saved: dict[str, float]          # the user's targets at this level, in %


@dataclass(frozen=True)
class _Move:
    """One plan: what is traded per unit, and each unit's value and share of the risk after it."""
    delta: np.ndarray
    v1: np.ndarray
    risk_now: np.ndarray
    risk_after: np.ndarray


def _unit_rows(st: _Study, mv: _Move) -> list[dict]:
    held, total, after = st.held, float(st.v0.sum()), mv.v1.sum()
    rows = []
    for i, (acct, sym) in enumerate(st.units):
        px_base = convert_amount(held.price[sym], held.ccy[sym], st.base) or 0.0
        rows.append({
            "key": f"{acct}|{sym}", "symbol": held.label[sym], "yf_symbol": sym, "currency": held.ccy[sym],
            "account_id": acct or None, "account": held.account.get(acct) if acct else None,
            "group": st.group[i], "group_label": st.g_label[st.group[i]],
            "price": round(held.price[sym], 4),
            "weight_now_pct": round(float(st.v0[i] / total) * 100, 2),
            "weight_after_pct": round(float(mv.v1[i] / after) * 100, 2),
            "risk_now_pct": round(float(mv.risk_now[i]) * 100, 2),
            "risk_after_pct": round(float(mv.risk_after[i]) * 100, 2),
            "target_risk_pct": round(float(st.shares[i]) * 100, 2),
            "target_source": st.g_source[st.group[i]],
            "trade_value": round(float(mv.delta[i]), 2),
            "shares": round(float(mv.delta[i]) / px_base, 4) if px_base > 0 else None,
        })
    return sorted(rows, key=lambda r: -r["risk_now_pct"])


def _group_rows(st: _Study, mv: _Move) -> list[dict]:
    total, after = float(st.v0.sum()), mv.v1.sum()
    rows = []
    for g, share in st.g_share.items():
        idx = [i for i, x in enumerate(st.group) if x == g]
        rows.append({
            "key": g, "label": st.g_label[g], "n": len(idx),
            "target_pct": round(share * 100, 2), "source": st.g_source[g],
            "budget_pct": st.saved.get(g),
            "weight_now_pct": round(float(st.v0[idx].sum() / total) * 100, 2),
            "weight_after_pct": round(float(mv.v1[idx].sum() / after) * 100, 2),
            "risk_now_pct": round(float(mv.risk_now[idx].sum()) * 100, 2),
            "risk_after_pct": round(float(mv.risk_after[idx].sum()) * 100, 2),
            "trade_value": round(float(mv.delta[idx].sum()), 2),
        })
    return sorted(rows, key=lambda r: -r["risk_now_pct"])


def _plan(st: _Study, delta: np.ndarray) -> dict:
    """The book before and after trading `delta`, per unit and per group."""
    v1 = st.v0 + delta
    mv = _Move(delta, v1, risk_balance.risk_shares(st.v0, st.cov), risk_balance.risk_shares(v1, st.cov))
    groups = _group_rows(st, mv)
    top2 = groups[:2]
    return {
        "rows": _unit_rows(st, mv), "groups": groups,
        "buy_value": round(float(delta[delta > 0].sum()), 2),
        "sell_value": round(float(-delta[delta < 0].sum()), 2),
        "vol_now_pct": round(risk_balance.book_vol_annual(st.v0, st.cov) * 100, 2),
        "vol_after_pct": round(risk_balance.book_vol_annual(v1, st.cov) * 100, 2),
        "top2": [g["label"] for g in top2],
        "top2_risk_now_pct": round(sum(g["risk_now_pct"] for g in top2), 1),
        "top2_risk_after_pct": round(sum(g["risk_after_pct"] for g in top2), 1),
        "max_risk_after_pct": round(float(mv.risk_after.max()) * 100, 1),
    }


def balance(account_id: Optional[str], cash: Optional[float], lookback: int, base_currency: str,
            level: str, target: str) -> dict:
    """The two plans, `rebalance` (sell and buy) and `add` (buy only), from one covariance.
    At level=account a unit is a holding in one account; else a holding over all of them."""
    if level not in LEVELS:
        raise HTTPException(status_code=400, detail=f"level must be one of {LEVELS}")
    base = report_currency(base_currency)
    scope = None if account_scope.is_all(account_id) else account_id
    saved = book_risk_budget.saved(scope).of(level)
    key = (f"{scope or 'all'}:{base}:{lookback}:{cash}:{book_monte_carlo.book_stamp(scope)}:{level}:{target}:"
           f"{json.dumps(saved, sort_keys=True)}")
    hit = _cache.get(key)
    if hit is not None:
        return hit

    empty = {"rows": [], "base_currency": base, "level": level,
             "note": "need at least 2 holdings with price history"}
    held = _held(scope, base, per_account=level == "account")
    if len(held.value) < 2:
        return empty
    symbols = list(dict.fromkeys(s for _, s in held.value))
    returns_df, excluded = price_frames.aligned_returns(symbols, lookback, ccy_map=held.ccy, base_currency=base)
    ok = set(returns_df.columns) if not returns_df.empty else set()
    units = [u for u in held.value if u[1] in ok]
    if len(units) < 2:
        why = sorted({e["reason"] for e in excluded if e["reason"].endswith(" rate")})
        return {**empty, "note": ", ".join(why)} if why else empty
    group, g_label = _groups_of(level, units, held)
    if level == "account" and len(set(group)) < 2:
        return {**empty, "note": "targets per account need the all-accounts view with at least 2 accounts"}

    # Two units of one symbol share its return series: perfectly correlated, as they are.
    cov = var_stats.ledoit_wolf(returns_df[[s for _, s in units]].values)
    shares, g_share, g_source = risk_balance.group_target_shares(group, saved if target != "equal" else {})
    st = _Study(base=base, held=held, units=units, v0=np.array([held.value[u] for u in units]), cov=cov,
                group=group, g_label=g_label, shares=shares, g_share=g_share, g_source=g_source, saved=saved)
    target_w = risk_balance.erc_weights(cov, shares)
    full = risk_balance.add_to_balance(st.v0, target_w)
    need = float(full.sum())
    frac = 1.0 if cash is None or need <= 0 else min(1.0, cash / need)
    budgets = {k: v for k, v in saved.items() if k in g_share}
    out = {
        "base_currency": base, "account_id": scope or "all", "lookback_days": int(len(returns_df)),
        "level": level, "invested_value": round(float(st.v0.sum()), 2),
        "equal_share_pct": round(100 / len(g_share), 2), "n_groups": len(g_share),
        "target_mode": "budget" if "budget" in g_source.values() else "equal",
        "budgets": budgets,
        "budgets_all": dict(saved),
        "budget_total_pct": round(sum(budgets.values()), 2),
        "rebalance": _plan(st, risk_balance.rebalance(st.v0, target_w)),
        "add": {**_plan(st, full * frac), "cash": round(float(full.sum() * frac), 2),
                "cash_to_balance": round(need, 2), "fraction_pct": round(frac * 100, 1)},
        "excluded": [{"symbol": held.label.get(e["symbol"], e["symbol"])}
                     for e in excluded if e["symbol"] in held.label],
    }
    _cache.set(key, out)
    return out


# ── Parity: equal risk against the weights held ──────────────────────────────

def _shares_held(account_id: Optional[str]) -> list[dict]:
    """The stock held, a row per market symbol in THB, at today's price: weights are MARKET
    value. Cost (price_entry) weights froze each holding at its entry size, so a winner that
    doubled looked unchanged and the trades were sized off the wrong book (fixed 2026-10-02)."""
    where, params = account_scope.and_where(account_id, "account_id")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT t.symbol, t.resolved_symbol, t.market, t.currency, t.account_id, "
            "t.price_entry, t.volume, a.currency acc_currency "
            "FROM trades t JOIN portfolio_accounts a ON t.account_id = a.id "
            f"WHERE win_loss = 'P'{where}",
            params,
        ).fetchall()
    positions = [dict(r) for r in rows]
    if not positions:
        return []
    risk_inputs.add_prices(positions)
    return [e for e in risk_inputs.book_of(positions, [], None, "THB")[2] if e["stock"] > 0]


def _action(row: dict, now: float, wanted: float, total: float) -> dict:
    trade_val = (wanted - now) * total
    price_base = convert_amount(float(row["price"] or 0), row["currency"], "THB")
    return {
        "symbol": row["label"],
        "action": "BUY" if wanted > now else "TRIM",
        "current_weight_pct": round(now * 100, 2),
        "optimal_weight_pct": round(wanted * 100, 2),
        "drift_pct": round((wanted - now) * 100, 2),
        "trade_value": round(trade_val, 0),
        "current_price": round(row["price"], 4) if row["price"] else None,
        "shares_change": round(trade_val / price_base, 2) if price_base > 0 else None,
    }


def parity(account_id: Optional[str], lookback: int) -> dict:
    """Equal-risk (ERC) weights against the ones held; a trade where they are over 3% apart."""
    nothing = {"current_weights": [], "optimal_weights": [], "rebalance_actions": []}
    held = _shares_held(account_id)
    if len(held) < 2:
        return nothing
    total = sum(e["stock"] for e in held)

    # Date-aligned covariance — same reason as the risk path: pairing two
    # markets' returns by row position mixes different dates, and one short
    # history must not truncate every other holding's.
    returns_df, _ = price_frames.aligned_returns([e["key"] for e in held], lookback)
    ok = set(returns_df.columns) if not returns_df.empty else set()
    held = [e for e in held if e["key"] in ok]
    if len(held) < 2:
        return nothing
    wanted = risk_balance.erc_weights(var_stats.ledoit_wolf(returns_df[[e["key"] for e in held]].values))
    now = np.array([e["stock"] / total for e in held])
    now = now / now.sum()

    pairs = [(e, float(a), float(b)) for e, a, b in zip(held, now, wanted)]
    actions = [_action(e, a, b, total) for e, a, b in pairs if abs(b - a) > 0.03]
    return {
        "current_weights": [{"symbol": e["label"], "weight_pct": round(a * 100, 2)} for e, a, _ in pairs],
        "optimal_weights": [{"symbol": e["label"], "weight_pct": round(b * 100, 2)} for e, _, b in pairs],
        "rebalance_actions": sorted(actions, key=lambda x: -abs(x["drift_pct"])),
        "method": "ERC_CCD_LedoitWolf",
        "portfolio_value": round(total, 2),
    }
