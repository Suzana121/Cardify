import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from app.importing import parser
from app.importing.categories import resolve_category
from app.importing.parser import StatementError, parse_statement

SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "statement_he.csv"
HEADER = "תאריך עסקה,שם בית העסק,סכום חיוב"


def csv_bytes(*lines: str, header: str = HEADER, encoding: str = "utf-8") -> bytes:
    return "\n".join([header, *lines]).encode(encoding)


def xlsx_bytes(*sheets: list[list]) -> bytes:
    book = openpyxl.Workbook()
    book.remove(book.active)
    for rows in sheets:
        sheet = book.create_sheet()
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_sample_statement():
    statement = parse_statement(SAMPLE.read_bytes())
    assert len(statement.rows) == 25
    assert [s.reason for s in statement.skipped] == ["refund or zero amount"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1255"])
def test_hebrew_encodings(encoding):
    statement = parse_statement(csv_bytes("01/10/2026,שופרסל,120.50", encoding=encoding))
    row = statement.rows[0]
    assert (row.merchant, row.amount, row.category) == ("שופרסל", Decimal("120.50"), "Food")


@pytest.mark.parametrize("raw", ["01/10/2026", "01-10-26", "01.10.2026", "2026-10-01"])
def test_date_formats_are_day_first(raw):
    assert parse_statement(csv_bytes(f"{raw},שופרסל,10")).rows[0].day == date(2026, 10, 1)


def test_excel_reads_every_sheet_and_repeated_headers():
    header = ["תאריך עסקה", "שם בית\nהעסק", "סכום חיוב"]
    content = xlsx_bytes(
        [
            ["פירוט עסקאות"],
            header,
            [datetime(2026, 10, 1), "שופרסל", 100],
            ['סה"כ', None, 100],
            ["עסקאות בחו״ל"],
            ["תאריך רכישה", "סכום חיוב", "שם בית עסק", "סכום מקורי", "מטבע מקור"],
            ["02/10/2026", 370, "AMAZON", 100, "USD"],
        ],
        [header, [datetime(2026, 10, 3), "ארומה", 30]],
    )
    rows = parse_statement(content).rows
    assert [r.merchant for r in rows] == ["שופרסל", "AMAZON", "ארומה"]
    assert (rows[1].amount, rows[1].currency) == (Decimal("100.00"), "USD")
    assert rows[1].amount_ils == Decimal("370.00")  # what the card was really charged


def test_instalment_uses_the_charged_amount():
    content = csv_bytes("01/10/2026,פוקס,1200,400", header="תאריך,בית עסק,סכום עסקה,סכום חיוב")
    assert parse_statement(content).rows[0].amount == Decimal("400.00")


def test_currency_symbol_inside_the_amount():
    row = parse_statement(csv_bytes('01/10/2026,Shop,"$1,000.00"')).rows[0]
    assert (row.amount, row.currency, row.amount_ils) == (Decimal("1000.00"), "USD", Decimal(3700))


def test_same_purchase_twice_in_a_day_is_kept():
    assert len(parse_statement(csv_bytes(*["01/10/2026,רכבת ישראל,27"] * 2)).rows) == 2


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("31/02/2026,שופרסל,10", "date"),
        ("01/10/2026,שופרסל,abc", "amount"),
        ("01/10/2026,שופרסל,-10", "refund"),
        ("01/10/2026,שופרסל,99999999999", "too large"),
        ("01/10/2026,X,10", "too short"),
    ],
)
def test_bad_rows_are_reported_not_hidden(line, reason):
    statement = parse_statement(csv_bytes(line, "01/10/2026,ארומה,10"))
    assert len(statement.rows) == 1
    assert statement.skipped[0].row == 2
    assert reason in statement.skipped[0].reason


@pytest.mark.parametrize(
    "content", [b"", b"hello,world\n1,2", b"PK\x03\x04broken", b"\xd0\xcf\x11\xe0broken", b"a\x00b"]
)
def test_unreadable_files(content):
    with pytest.raises(StatementError):
        parse_statement(content)


def test_row_limit(monkeypatch):
    monkeypatch.setattr(parser, "MAX_ROWS", 3)
    with pytest.raises(StatementError, match="more than 3 rows"):
        parse_statement(csv_bytes(*["01/10/2026,שופרסל,10"] * 3))


@pytest.mark.parametrize(
    ("raw", "merchant", "expected"),
    [
        ("מזון וצריכה", "whatever", "Food"),
        ("שונות", "סופר-פארם", "Health"),  # not Food, although "סופר" is a supermarket word
        ("", "PALACE BAR", "Other"),  # "ace" only matches as a whole word
        ("", "MARRIOTT HOTELS", "Travel"),
        ("לא מוכר", "Unknown", "Other"),
    ],
)
def test_categories(raw, merchant, expected):
    assert resolve_category(raw, merchant) == expected
