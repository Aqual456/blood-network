# Architecture

A modular monolith plus one worker. Matching and reservation must share a transaction, so splitting them into services would replace a row lock with a distributed protocol and gain nothing.

```mermaid
flowchart LR
  B[Browser<br/>Next.js] -->|REST, SSE| A[API<br/>FastAPI]
  A -->|one transaction| P[(PostgreSQL + PostGIS<br/>source of truth)]
  A -.->|login limits| R[(Redis)]
  W[Worker] -->|reads outbox| P
  W -->|publish| K[[Kafka]]
  K -->|consume| W
  W -->|activity feed, NOTIFY| P
  P -->|LISTEN| A
  W -->|queued messages| N[n8n]
  N -->|SMTP| M[Local inbox<br/>Mailpit]
  W -->|every minute| D[(Warehouse<br/>schema dw)]
  D -->|daily demand| F[7-day forecast]
```

| Component | Responsibility | If it fails |
|---|---|---|
| API | Authentication, use cases, live stream | Stateless: restart it, or run several |
| PostgreSQL | All state and every invariant | Writes stop. Nothing is guessed |
| Worker | Outbox relay, projection, returning lapsed holds | Reservations continue; the feed lags, then catches up |
| Kafka | Event distribution | Events wait in the outbox |
| n8n | Sends messages | They wait in the queue; everything else continues |
| Redis | Shared rate limit | Falls back to a per-process limit |

## Messages
The transaction that records an event in the read model also stores its messages, so a message exists if and only if the event was recorded. A dispatcher leases queued messages, emergencies first, and posts them to an n8n webhook protected by a key. n8n emails them and confirms. Failures retry with growing delays; after repeated failures a circuit breaker stops calling n8n for a while, without using up attempts. Delivery is **at least once**: if a confirmation is lost, an email can arrive twice. Names and texts are escaped in the email.

## Warehouse and forecast
`dw` is a star schema in the same PostgreSQL: requests by day, blood group, district and hospital. A load runs every minute from a watermark with a 10-minute overlap, so late rows are not missed and repeats change nothing. Drills and live traffic are excluded. A separate database would only pay off at a much larger size.

Six simple models are compared by rolling-origin backtest and the best on earlier weeks is used. The chance of a shortage compares expected demand with stock that will still be in date, in that district only.

## Data model

```mermaid
erDiagram
  DISTRICT ||--o{ HOSPITAL : contains
  DISTRICT ||--o{ BLOOD_BANK : contains
  HOSPITAL ||--o{ BLOOD_REQUEST : raises
  BLOOD_BANK ||--o{ BLOOD_UNIT : stocks
  BLOOD_BANK ||--o{ DONOR : registers
  BLOOD_REQUEST ||--o{ RESERVATION : "one per bank"
  BLOOD_BANK ||--o{ RESERVATION : prepares
  RESERVATION ||--|{ RESERVATION_UNIT : holds
  BLOOD_UNIT ||--o{ RESERVATION_UNIT : "at most one unreleased"
  SIMULATION_RUN ||--o{ BLOOD_REQUEST : tags
  BLOOD_UNIT {
    uuid id PK
    enum abo
    enum rhd
    enum component
    timestamptz expires_at
    enum status
  }
  RESERVATION_UNIT {
    uuid reservation_id PK
    uuid unit_id PK
    timestamptz released_at "null means live"
  }
```

Not drawn: `compatibility_rule`, `app_user`, `refresh_token`, `idempotency_key`, `outbox_event`, `processed_event`, `activity_feed`, and `audit_log` (range-partitioned by month). The full definition is `backend/migrations/versions/0001_core.sql`.

## The reservation transaction

```mermaid
sequenceDiagram
  participant H as Hospital
  participant A as API
  participant P as PostgreSQL
  H->>A: POST /reserve, Idempotency-Key
  A->>P: BEGIN, set caller identity
  A->>P: INSERT idempotency key
  Note over P: a concurrent duplicate waits here
  A->>P: claim_units()
  Note over P: lock the request, rank stock,<br/>lock units FOR UPDATE SKIP LOCKED,<br/>mark RESERVED, insert reservations
  A->>P: INSERT outbox events, store the answer
  A->>P: COMMIT
  A-->>H: units held for 30 minutes
```

Why no unit can be sold twice, in layers:

1. `FOR UPDATE SKIP LOCKED` gives a row to one transaction. Rivals take the next best unit instead of queueing.
2. Under READ COMMITTED, PostgreSQL re-checks `status='AVAILABLE'` on the newest row version after locking, so a stale snapshot cannot resell a unit.
3. A trigger rejects illegal state changes and expired units. It uses `clock_timestamp()`, because `now()` is frozen when the transaction starts.
4. The partial unique index `one_live_claim_per_unit` rejects a second live claim even if all the code above is wrong.

READ COMMITTED is enough because every invariant lives on a row we lock or in a unique index. SERIALIZABLE would add retries without adding safety here.

**Lock order** is always request → reservation → units by ascending id, so our write paths cannot deadlock each other. Retries on `40P01` remain as a safety net. Retrying alone is not a fix: each deadlock first costs `deadlock_timeout` (1 s by default).

## Events

```mermaid
flowchart LR
  T[Business transaction] -->|same commit| O[(outbox_event)]
  O -->|single active relay| K[[Kafka topic]]
  K --> C{Consumer}
  C -->|new event| F[(activity_feed)]
  C -->|seen before| X[ignored]
  C -->|invalid| D[[topic.dlq]]
```

Writing to the database and to Kafka separately is unsafe: a crash between them loses an event or announces one that never happened. The outbox makes the event part of the commit. Delivery is **at least once**. `processed_event` and the feed row commit together, so the *effect on this one table* happens once. That is not end-to-end exactly-once, and we do not claim it is.

Order holds per key within one topic only. `ReservationConfirmed` and `ReservationDispatched` are on different topics, so consumers must not assume one arrives before the other.

## Decisions that differ from the brief

| Brief | Decision | Why |
|---|---|---|
| Rank by distance, then expiry | Rank by distance **band**, then expiry | Exact distances almost never tie, so expiry would never matter and FEFO would be dead |
| Reservations have no time limit | Holds lapse after 30 minutes | Otherwise an abandoned request locks blood until it expires |
| "No efficient way to find blood" | The gap is *reservation* | The government's e-RaktKosh portal already publishes stock. It lists availability; this project holds units transactionally |
| Security in phase 6 | Security from the start | Row-level security shapes every query and is painful to add later |
| Shard by state | Not in the core | One node serves this load (see the report). Sharding would turn cross-state reservations into distributed transactions |
| WebSocket or SSE | SSE | Traffic is one-way; SSE resumes with Last-Event-ID |

## Accounts

```mermaid
stateDiagram-v2
  [*] --> PENDING: hospital or blood bank signs up
  PENDING --> ACTIVE: administrator approves
  PENDING --> REJECTED: with a reason
  REJECTED --> ACTIVE: approved after all
  ACTIVE --> SUSPENDED: with a reason
  SUSPENDED --> ACTIVE: access restored
```

A trigger enforces these steps, and each decision is audited. Until approval, an organisation is left out of national figures and a bank's stock is never offered. Suspending a bank withdraws its stock in the same transaction. Access tokens are signed and last 15 minutes, so the API also checks the account's status, cached for 5 seconds: a suspended user is out within seconds.

Sign-up returns the same answer whether or not the email is known. The account state is shown only after the correct password. Administrators cannot sign up; they accept a single-use 48-hour link whose token is stored only as a hash and sits after `#`, so it never reaches a server log.

## Live checks

`labs/checks.py` runs edge cases against the running system as the ordinary application role. Its hospitals and banks carry `is_test`, sit far out at sea, and are excluded from national figures. Requests from checks, drills and live traffic all carry a `simulation_id`, so they never count as real demand.

## Trust boundaries

`bn_app` does not own the tables, cannot bypass row-level security, and cannot alter the audit log. It does set its own identity (`bn.role`, `bn.org_id`) per transaction, so row-level security protects against a **forgotten WHERE clause**, not against someone running arbitrary SQL as `bn_app`. A database superuser can still alter the audit log; stopping that needs an external append-only copy.
