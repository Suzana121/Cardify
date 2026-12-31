from datetime import UTC, datetime, timedelta
from pathlib import Path

from tests.api.conftest import register_and_login

SAMPLE = (Path(__file__).resolve().parents[2] / "samples" / "statement_he.csv").read_bytes()


def upload(client, headers, content: bytes, name="statement.csv"):
    return client.post("/transactions/import", files={"file": (name, content)}, headers=headers)


def statement(*rows: str) -> bytes:
    return "\n".join(["date,merchant,amount", *rows]).encode()


def codes(txn) -> set[str]:
    return {h["rule_code"] for h in txn["rule_hits"]}


def test_sample_statement_end_to_end(client, auth_headers):
    r = upload(client, auth_headers, SAMPLE)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["imported"] == 25
    assert body["skipped"] == [{"row": 28, "reason": "refund or zero amount"}]
    assert [t["merchant"] for t in body["flagged"]] == ["CRYPTO EXCHANGE", "TOKYO HOTEL"]
    assert codes(body["flagged"][0]) >= {
        "HIGH_AMOUNT_VS_MEDIAN",
        "NEW_MERCHANT",
        "FOREIGN_CURRENCY",
    }
    assert client.get("/transactions", headers=auth_headers).json()["total"] == 25


def test_busy_day_is_not_a_velocity_burst(client, auth_headers):
    rows = [f"01/10/2026,Shufersal,{100 + i}" for i in range(8)]
    assert upload(client, auth_headers, statement(*rows)).json()["flagged"] == []

    # Nor do imported rows add up to a burst for a live payment at the same moment.
    r = client.post(
        "/transactions",
        json={"merchant": "Shufersal", "amount": "100", "occurred_at": "2026-10-01T12:00:00Z"},
        headers=auth_headers,
    )
    assert "VELOCITY" not in codes(r.json())


def test_rows_are_scored_in_date_order(client, auth_headers):
    """The expensive payment is written first but happened last, so it has history behind it."""
    rows = ["20/10/2026,Casino,3000"] + [f"{d:02}/10/2026,Shufersal,100" for d in range(1, 11)]
    flagged = upload(client, auth_headers, statement(*rows)).json()["flagged"]
    assert [t["merchant"] for t in flagged] == ["Casino"]
    assert flagged[0]["occurred_at"].startswith("2026-10-20")
    assert flagged[0]["time_known"] is False


def test_later_history_does_not_affect_older_payments(client, auth_headers):
    start = datetime(2026, 11, 1, 9, tzinfo=UTC)
    for i in range(6):
        body = {
            "merchant": "Shufersal",
            "amount": "100",
            "occurred_at": (start + timedelta(days=i)).isoformat(),
        }
        client.post("/transactions", json=body, headers=auth_headers)
    old = upload(client, auth_headers, statement("01/10/2026,Casino,3000")).json()
    assert old["flagged"] == []


def test_same_file_is_rejected_only_for_the_same_user(client, auth_headers):
    assert upload(client, auth_headers, SAMPLE).status_code == 201
    assert upload(client, auth_headers, SAMPLE, name="renamed.csv").status_code == 409
    assert client.get("/transactions", headers=auth_headers).json()["total"] == 25
    other = register_and_login(client, "eve@example.com")
    assert upload(client, other, SAMPLE).status_code == 201


def test_bad_files_store_nothing(client, auth_headers):
    assert upload(client, auth_headers, b"not a statement").status_code == 422
    assert upload(client, auth_headers, statement("bad,Shop,10")).status_code == 422
    assert upload(client, auth_headers, b"x" * (5 * 1024 * 1024 + 1)).status_code == 413
    assert client.get("/transactions", headers=auth_headers).json()["total"] == 0


def test_import_requires_auth(client):
    assert upload(client, {}, SAMPLE).status_code == 401
