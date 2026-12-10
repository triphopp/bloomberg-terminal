"""Fund fact sheet — the book's month-end performance, risk and holdings as a PDF (XeLaTeX).

    from fact_sheet import build
    build(as_of=date(2026, 11, 30))            # personal book
    build(account_id="fund:<id>")              # one fund

CLI: `python backend/scripts/fact_sheet.py --help`. Monthly by itself:
`fact_sheet_scheduler.py` (`FACT_SHEET_AUTO`). Plan: memory/plans/fund-fact-sheet.md.
"""
from .builder import FactSheetError, build, list_sheets, output_root, pdf_name  # noqa: F401
