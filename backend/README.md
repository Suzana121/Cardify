# Cardify backend

Receives credit-card transactions, one at a time or as a statement file, scores each one against
**that user's own spending history** with an explainable rule engine, and flags the suspicious ones,
saying *why* each was flagged.

## Tech stack

FastAPI · SQLAlchemy 2.0 · PostgreSQL 16 · Alembic · Pydantic v2 · JWT (PyJWT + Argon2id) ·
pytest · ruff · Docker · GitHub Actions

## Architecture

```mermaid
flowchart LR
    C[Client] -->|JWT| API[FastAPI routes]
    API --> S[create_and_score]
    S --> CTX[build_user_context<br/>SQL: median, merchants,<br/>categories, velocity]
    CTX --> DB[(PostgreSQL)]
    S --> E[Rule engine<br/>pure functions]
    E -->|score + reasons| S
    S -->|transaction + rule_hits| DB
```

1. `POST /transactions` converts the amount to ILS.
2. `build_user_context` asks Postgres what is normal for this user: median spend
   (`percentile_cont`), whether the merchant and category were seen before, and how many transactions
   arrived in the last 10 minutes. Transactions the user confirmed as fraud are excluded.
3. Every rule looks at the transaction plus that context. The scores of the rules that fired are
   summed, capped at 100, and a total of **≥ 50** (`FLAG_THRESHOLD`) marks the transaction `FLAGGED`.
4. The transaction is stored with one `rule_hits` row per reason, so every decision can be explained.

## Fraud rules

| Rule | Fires when | Score |
|---|---|---|
| `VELOCITY` | 5+ transactions within 10 minutes | 50 |
| `HIGH_AMOUNT_VS_MEDIAN` | amount > 5× the user's median spend | 40 |
| `LARGE_ABSOLUTE_AMOUNT` | amount > 10,000 ILS | 40 |
| `NEW_MERCHANT` | first time at this merchant (case-insensitive) | 20 |
| `FOREIGN_CURRENCY` | currency is not ILS | 15 |
| `RARE_CATEGORY` | category is < 1% of the user's history | 10 |

Rules that compare against history stay silent until the user has 5 transactions (no false alarms on cold start).
Adding a rule means writing one small class in [`app/fraud/rules.py`](app/fraud/rules.py) and adding it to `DEFAULT_RULES`.

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/auth/register` | Create an account |
| `POST` | `/auth/login` | OAuth2 password form → JWT access token |
| `POST` | `/auth/logout` | End this session |
| `POST` | `/auth/change-password` | Needs the current password, ends all other sessions |
| `GET` | `/auth/me` | Current user |
| `POST` | `/transactions` | Submit and score a transaction |
| `POST` | `/transactions/import` | Import a statement file (CSV, XLSX, XLS) and score every payment |
| `GET` | `/transactions?status=FLAGGED&limit=20&offset=0` | List your transactions |
| `GET` | `/transactions/{id}` | One transaction with its reasons |
| `PATCH` | `/transactions/{id}/review` | Confirm `legit` or `fraud` |
| `GET` | `/stats/summary` | Counts by status, flag rate, most common rules |
| `GET` | `/health` | Liveness + database check |

Users only ever see their own transactions. Another user's id returns 404.

```bash
curl -X POST localhost:8000/auth/login -d 'username=demo@cardify.dev&password=demo-pass-123'
# {"access_token": "eyJ...", "token_type": "bearer"}

curl -X POST localhost:8000/transactions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"merchant": "Overseas Shop", "amount": 2500, "currency": "USD", "category": "Other"}'
```

```json
{
  "id": 201, "merchant": "Overseas Shop", "amount": "2500.00", "currency": "USD",
  "amount_ils": "9250.00", "risk_score": 75, "status": "FLAGGED",
  "rule_hits": [
    {"rule_code": "HIGH_AMOUNT_VS_MEDIAN", "reason": "Amount is 99.1x your typical (median) spend", "score": 40},
    {"rule_code": "NEW_MERCHANT", "reason": "First transaction at this merchant", "score": 20},
    {"rule_code": "FOREIGN_CURRENCY", "reason": "Transaction in foreign currency (USD)", "score": 15}
  ]
}
```

## Security

| Data | Who can read it | Who can change it |
|---|---|---|
| Account | The user | The user; a new password needs the current one |
| Transactions, reasons, statistics, imports | The user who owns them | The user who owns them |

There is no admin role. The user is always taken from the verified session, never from the request.

- **Passwords:** 15 to 128 characters, in any language, hashed with Argon2id.
- **Guessing:** after 5 failures an account is blocked for 1 minute, doubling up to 15. An unknown email behaves the same.
- **Sessions:** every token belongs to a session in the database, so logout and a password change end it immediately.
- **JWT secret:** the server does not start without a `JWT_SECRET` of at least 32 characters.

Not done yet: email verification and password reset (both need an email service), and limits per IP address.
Until emails are verified, registration reveals whether an address already has an account.

## Importing a statement

```bash
curl -X POST localhost:8000/transactions/import \
  -H "Authorization: Bearer $TOKEN" -F file=@samples/statement_he.csv
```

The response lists the flagged payments with their reasons, and every row that was skipped and why.

- Hebrew and English headers, UTF-8 and Windows-1255, several sheets, and repeated header rows are supported.
- Rows are scored in date order, and only against payments that came before them.
- Statements give a day but no time, so imported rows never trigger `VELOCITY`.
- Foreign purchases keep their original currency, with the ILS amount that was really charged.
- The same file cannot be imported twice by the same user.
- Limits: 5 MB and 5,000 rows.

The parser was tested with synthetic files only, not yet with a real export from each card company.

## Run locally

Requires Docker Desktop.

```bash
docker compose up --build                            # API on http://localhost:8000/docs
docker compose exec api python -m scripts.seed       # demo user + 200 transactions
```

### Tests

The tests run against a real Postgres database (`cardify_test`, created by the compose setup) and
apply the real Alembic migrations first.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
docker compose up -d db
pytest --cov=app
ruff check . && ruff format --check .
```

## Operations

- **Logs:** one JSON line per request on stdout, with a request id, route, status and duration. No emails,
  amounts, query strings or tokens. Every response carries the same id in `X-Request-ID`.
- **Errors:** an unexpected error returns a plain 500 with the request id. The details are only in the log.
- **Health:** `GET /health` answers 503 when the database is unreachable. Point an uptime monitor at it.
- **Dependencies:** exact versions are locked in `requirements.txt` and `requirements-dev.txt`. After editing
  `pyproject.toml`, rebuild both with [uv](https://docs.astral.sh/uv/) (add `--upgrade` for newer versions):

```bash
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.txt
uv pip compile pyproject.toml --extra dev -c requirements.txt --universal --python-version 3.12 --generate-hashes -o requirements-dev.txt
```

Not set up yet: a permanent database with backups, and alerts when something fails.

## Project layout

```
app/
  api/routes/      auth, transactions, stats
  core/            settings, logging, password hashing, JWT
  db/              engine + session
  importing/       statement parser, category mapping
  fraud/           context.py (SQL profile), rules.py, engine.py
  models/          SQLAlchemy models
  schemas/         Pydantic request/response models
  services/        currency conversion, scoring, statement import
alembic/           migrations
scripts/seed.py    demo data
samples/           synthetic statement to try the import with
tests/unit/        rules + engine, no database
tests/api/         end-to-end HTTP tests against Postgres
```
