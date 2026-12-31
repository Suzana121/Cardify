# Cardify

Cardify reads a credit-card statement, finds the payments that look unusual **for that specific person**,
and explains why each one was flagged.

## What works today

| Part | Folder | Status |
|---|---|---|
| New backend: FastAPI, PostgreSQL, explainable rules, Hebrew statement import | [`backend/`](backend/) | Working, tested |
| Android app: Kotlin, Jetpack Compose | [`android/`](android/) | Original version, still connected to the legacy backend |
| Legacy backend: Flask, Firestore, Isolation Forest, chat, PDF reports | [`legacy-backend/`](legacy-backend/) | Kept until its features move to the new backend |

```mermaid
flowchart LR
    F[Statement file<br/>CSV / Excel] --> P[Parser]
    P --> C[User context<br/>only earlier payments]
    C --> R[Rule engine]
    R -->|score + reasons| DB[(PostgreSQL)]
    APP[Android app] -.today.-> L[Legacy Flask backend]
    APP -.planned.-> API[New backend]
    API --> P
```

## Try it

Requires Docker.

```bash
cd backend
docker compose up --build
```

Open http://localhost:8000/docs, create a user, log in, and upload
[`backend/samples/statement_he.csv`](backend/samples/statement_he.csv) to `POST /transactions/import`.
Two of the 25 payments are flagged, each with its reasons.

More details, rules and tests: [`backend/README.md`](backend/README.md).

## What's next

The improvement ideas, open for anyone on the team to pick: [`docs/IMPROVEMENTS.md`](docs/IMPROVEMENTS.md) (Hebrew).

## Credits

Cardify began as a team final project by **Suzana**, **Ora Shahar**, **ShiraDiamant** and **Lilach Shekter**.
The Android app and the legacy backend here are their joint work; the full commit history is in the
[original repository](https://github.com/Suzana121/Smart-Credit-Card-Transaction-Analysis).

The new backend is based on Suzana's
[cardify-fraud-api](https://github.com/Suzana121/cardify-fraud-api).
