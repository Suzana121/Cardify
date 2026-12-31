import hashlib
from datetime import UTC, date, datetime, time

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.fraud.context import TransactionInput
from app.importing.parser import Statement, StatementError, parse_statement
from app.models import StatementImport, Transaction, User
from app.services.transactions import score_and_add


class DuplicateImportError(Exception):
    pass


def day_to_datetime(day: date) -> datetime:
    """Noon UTC is the same calendar day in UTC and in Israel, so the date never shifts."""
    return datetime.combine(day, time(12), tzinfo=UTC)


def import_statement(
    db: Session, user: User, file_name: str, content: bytes
) -> tuple[StatementImport, list[Transaction], Statement]:
    """Score and store every transaction in a statement. Either the whole file is saved or none."""
    file_hash = hashlib.sha256(content).hexdigest()
    if db.scalar(
        select(StatementImport.id).where(
            StatementImport.user_id == user.id, StatementImport.file_hash == file_hash
        )
    ):
        raise DuplicateImportError

    statement = parse_statement(content)
    if not statement.rows:
        raise StatementError("No valid transactions were found in the file.")

    record = StatementImport(
        user_id=user.id, file_name=file_name.replace("\x00", "")[:255], file_hash=file_hash
    )
    db.add(record)
    try:
        db.flush()
    except IntegrityError:  # the same file was uploaded twice at the same moment
        db.rollback()
        raise DuplicateImportError from None

    # Oldest first: each transaction is judged only by what came before it.
    transactions = [
        score_and_add(
            db,
            user,
            TransactionInput(
                merchant=row.merchant,
                amount_ils=row.amount_ils,
                currency=row.currency,
                category=row.category,
                occurred_at=day_to_datetime(row.day),
                time_known=False,
            ),
            amount=row.amount,
            import_id=record.id,
        )
        for row in sorted(statement.rows, key=lambda r: r.day)
    ]
    db.commit()
    return record, transactions, statement
