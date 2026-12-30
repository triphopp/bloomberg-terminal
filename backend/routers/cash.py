"""Cash — /api/v2/portfolio/cash* (PORT → CASH, the money form). Routes only: what
they do is cash_entries.py.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query

import api_schemas
import cash_entries
from book_guard import book_guard
from cash_entries import CashIn, CashReconcileIn, CashTransferIn
from routers import portfolio_v2

router = APIRouter(prefix="/api/v2/portfolio", dependencies=[Depends(book_guard)])


@router.get("/cash")
def list_cash(account_id: Optional[str] = Query(None)):
    return cash_entries.listed(account_id)


@router.post("/cash", status_code=201)
def add_cash(body: CashIn):
    return cash_entries.add(body)


@router.post("/cash/transfer", status_code=201)
def transfer_cash(body: CashTransferIn):
    return cash_entries.transfer(body)


@router.put("/cash/{entry_id}")
def update_cash(entry_id: str, body: CashIn):
    return cash_entries.update(entry_id, body)


@router.delete("/cash/{entry_id}")
def delete_cash(entry_id: str):
    return cash_entries.delete(entry_id)


@router.get("/cash/adjustments", responses={200: {"model": list[api_schemas.CashAdjustmentOut]}})
def list_cash_adjustments(account_id: Optional[str] = Query(None)):
    """Newest first. `sub_balances` = what each sub-port held, when the edit said so."""
    return cash_entries.adjustments(account_id)


@router.post("/cash/reconcile", status_code=201)
def reconcile_cash(body: CashReconcileIn):
    return cash_entries.reconcile(body, portfolio_v2.get_summary)


@router.delete("/cash/adjustments/{adj_id}")
def delete_cash_adjustment(adj_id: str):
    return cash_entries.delete_adjustment(adj_id)
