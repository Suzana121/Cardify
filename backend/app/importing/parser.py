"""Read an Israeli credit-card statement (CSV, XLSX or XLS) into plain rows.

Statements start with title lines, may repeat the header for a "transactions abroad" section, and
may keep that section on another sheet. So every sheet is scanned, and each header row that is found
sets the column mapping for the rows below it.
"""

import csv
import io
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import islice
from typing import Any

import openpyxl
import xlrd

from app.importing.categories import resolve_category
from app.services.currency import HOME_CURRENCY, SUPPORTED_CURRENCIES, to_ils

MAX_ROWS = 5_000
MAX_COLUMNS = 60
MAX_AMOUNT = Decimal(1_000_000)

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("תאריך עסקה", "תאריך רכישה", "תאריך", "date"),
    "merchant": (
        "שם בית העסק", "שם בית עסק", "בית עסק", "שם העסק", "שם מוטב", "תיאור", "פרטים", "merchant",
    ),
    "charged": ("סכום חיוב", 'סכום בש"ח', "סכום", "חיוב", "amount"),
    "charged_currency": ("מטבע חיוב", "מטבע לחיוב", "מטבע", "currency"),
    "original": ("סכום עסקה מקורי", "סכום עסקה", "סכום מקורי", "סכום המקור"),
    "original_currency": ("מטבע עסקה מקורי", "מטבע עסקה", "מטבע מקור", "מטבע מקורי"),
    "category": ("קטגוריה", "ענף", "category"),
}  # fmt: skip

CURRENCY_NAMES = {
    "₪": "ILS", "שח": "ILS", 'ש"ח': "ILS", "ש״ח": "ILS", "NIS": "ILS", "שקל": "ILS",
    "$": "USD", "דולר": "USD", "€": "EUR", "אירו": "EUR", "יורו": "EUR", "£": "GBP",
}  # fmt: skip

DATE_FORMATS = ("%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d")


class StatementError(ValueError):
    """The file as a whole cannot be read. The message is safe to show to the user."""


@dataclass(frozen=True)
class StatementRow:
    merchant: str
    amount: Decimal
    currency: str
    amount_ils: Decimal
    category: str
    day: date


@dataclass(frozen=True)
class SkippedRow:
    row: int
    reason: str


@dataclass
class Statement:
    rows: list[StatementRow] = field(default_factory=list)
    skipped: list[SkippedRow] = field(default_factory=list)


class _SkipRow(Exception):
    pass


def parse_statement(content: bytes) -> Statement:
    statement = Statement()
    header_found = False
    total_rows = 0
    for sheet in _read_sheets(content):
        columns: dict[str, int] | None = None
        for number, cells in enumerate(sheet, start=1):
            total_rows += 1
            if total_rows > MAX_ROWS:
                raise StatementError(f"The file has more than {MAX_ROWS:,} rows.")
            if header := _match_header(cells):
                columns, header_found = header, True
                continue
            if columns is None:
                continue
            values = {name: cells[i] if i < len(cells) else None for name, i in columns.items()}
            merchant = _text(values["merchant"])
            if not merchant or _is_summary(merchant):
                continue
            try:
                statement.rows.append(_parse_row(merchant, values))
            except _SkipRow as e:
                statement.skipped.append(SkippedRow(row=number, reason=str(e)))
    if not header_found:
        raise StatementError("No header row with a date, a merchant and an amount was found.")
    return statement


def _take(rows: Iterable[list[Any]]) -> list[list[Any]]:
    """Read now, so a damaged file fails inside _read_sheets. One extra row reveals the limit."""
    return list(islice(rows, MAX_ROWS + 1))


def _read_sheets(content: bytes) -> Iterator[list[list[Any]]]:
    # Trust the content, not the file extension.
    try:
        if content.startswith(b"PK\x03\x04"):
            book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            for sheet in book.worksheets:
                sheet.reset_dimensions()  # some exports declare a wrong sheet size
                yield _take(list(r[:MAX_COLUMNS]) for r in sheet.iter_rows(values_only=True))
            return
        if content.startswith(b"\xd0\xcf\x11\xe0"):
            xls = xlrd.open_workbook(file_contents=content)
            for sheet in xls.sheets():
                yield _take(_xls_row(xls, sheet, i) for i in range(sheet.nrows))
            return
    except Exception as e:  # damaged files raise many different library errors
        raise StatementError("The Excel file is damaged or not supported.") from e

    if b"\x00" in content:
        raise StatementError("Unsupported file. Upload a CSV or Excel statement.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1255", errors="replace")
    try:
        yield _take(row[:MAX_COLUMNS] for row in csv.reader(io.StringIO(text), _delimiter(text)))
    except csv.Error as e:
        raise StatementError("The CSV file is damaged.") from e


def _delimiter(text: str) -> type[csv.Dialect]:
    class Dialect(csv.excel):
        delimiter = max(",;\t", key=text[:5000].count)

    return Dialect


def _xls_row(book: xlrd.Book, sheet: xlrd.sheet.Sheet, index: int) -> list[Any]:
    return [
        xlrd.xldate_as_datetime(cell.value, book.datemode)
        if cell.ctype == xlrd.XL_CELL_DATE
        else cell.value
        for cell in sheet.row(index)[:MAX_COLUMNS]
    ]


def _match_header(cells: list[Any]) -> dict[str, int] | None:
    names = [_text(c).lower() for c in cells]
    columns = {
        name: names.index(alias)
        for name, aliases in COLUMN_ALIASES.items()
        if (alias := next((a for a in aliases if a in names), None))
    }
    has_amount = "charged" in columns or "original" in columns
    return columns if {"date", "merchant"} <= columns.keys() and has_amount else None


def _parse_row(merchant: str, values: dict[str, Any]) -> StatementRow:
    if len(merchant) < 2:
        raise _SkipRow("merchant name is too short")
    day = _parse_date(values["date"])
    amount, currency, amount_ils = _resolve_amount(values)
    return StatementRow(
        merchant=merchant[:255],
        amount=amount,
        currency=currency,
        amount_ils=amount_ils,
        category=resolve_category(_text(values.get("category")), merchant),
        day=day,
    )


def _resolve_amount(values: dict[str, Any]) -> tuple[Decimal, str, Decimal]:
    """Return (amount, currency, amount in ILS).

    A foreign purchase is kept in its own currency, with the ILS amount the card was really
    charged. Otherwise the charged amount is used, so an instalment counts as one payment and not
    as the full price.
    """
    charged, charged_cur = _parse_money(values.get("charged"), values.get("charged_currency"))
    original, original_cur = _parse_money(values.get("original"), values.get("original_currency"))
    if charged is None:
        charged, charged_cur = original, original_cur
    if charged is None:
        raise _SkipRow("missing or invalid amount")
    if charged <= 0:
        raise _SkipRow("refund or zero amount")
    if charged_cur not in SUPPORTED_CURRENCIES:
        raise _SkipRow(f"unsupported currency ({charged_cur})")
    charged_ils = to_ils(charged, charged_cur)
    if charged > MAX_AMOUNT or charged_ils > MAX_AMOUNT * 5 or (original or 0) >= 10**10:
        raise _SkipRow("amount is too large")
    if original is not None and original > 0 and original_cur != HOME_CURRENCY:
        return original, original_cur, charged_ils
    return charged, charged_cur, charged_ils


def _parse_money(raw: Any, raw_currency: Any) -> tuple[Decimal | None, str]:
    text = _text(raw)
    currency = _parse_currency(_text(raw_currency)) or _parse_currency(
        re.sub(r"[\d.,\s+-]", "", text)
    )
    digits = re.sub(r"[^\d.-]", "", text)
    try:
        amount = Decimal(digits).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, currency or HOME_CURRENCY
    return amount, currency or HOME_CURRENCY


def _parse_currency(text: str) -> str | None:
    if known := CURRENCY_NAMES.get(text.upper()):
        return known
    return text.upper() if re.fullmatch(r"[A-Za-z]{3}", text) else None


def _parse_date(raw: Any) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = re.sub(r"[/.]", "-", _text(raw).split(" ")[0])
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise _SkipRow("missing or invalid date")


def _is_summary(merchant: str) -> bool:
    return merchant.startswith(('סה"כ', "סה״כ", "סהכ", "סך הכל")) or merchant.lower() == "total"


def _text(raw: Any) -> str:
    """Cell as one clean line, without the invisible direction marks Hebrew exports contain."""
    if raw is None:
        return ""
    return " ".join(re.sub(r"[\x00\u200e\u200f\u202a-\u202e\ufeff]", "", str(raw)).split())
