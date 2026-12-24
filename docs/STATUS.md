# Status

"Verified" means it ran and passed, in the environments named in the performance report.

## Done and verified
- Sign-up for hospitals and blood banks, administrator approval, rejection, suspension, and single-use administrator invitations
- Login, refresh rotation with theft detection, roles, row-level security
- Inventory, compatibility engine, PostGIS matching with reasons, reservations and their full lifecycle
- Idempotency, lapsing holds, expiry sweep, transactional outbox, dead-letter path
- Encrypted donor phone numbers with key rotation; masked display; audited reveal
- Append-only audit log with monthly partitions
- Command centre: live map, feed, emergency drill, reset, integrity checks, race lab
- Labs: double booking, deadlock, query optimisation, streaming replication, manual failover, point-in-time recovery, load test
- Proving ground: 23 live edge-case checks (competition, medical safety, scarcity, failure, security, whole system), tested to fail when the engine is broken
- Live traffic: continuous **synthetic** demand, dispatch and donation. No real hospital data is connected
- Docker: all images build and every service is healthy on Windows 11 with Docker Desktop 4.103 (24 December 2026)
- **Apache Kafka 3.9:** real broker on the laptop, including stopping it mid-work: nothing lost, order kept per key
- **Messages:** emergency broadcasts, unmet critical requests and reservation changes go through a real n8n workflow into a real mail server; tested with n8n stopped. The inbox is local: **no email leaves the computer**
- **Warehouse and 7-day forecast:** star schema, incremental load, reconciliation, six models with a backtest against a baseline. Data is synthetic
- 122 automated tests; each integration test also re-checks the database invariants

## Built, not verified here
- **Redis rate limiting:** Redis runs in Compose, but only the in-process fallback has tests
- **GitHub Actions:** not run yet

## Partial
- **Metrics:** exposed at `/metrics`. No Prometheus, Grafana or tracing yet
- **CQRS:** the activity feed is an asynchronous read model; there is no event-sourcing experiment
- **Backup:** recovery is proven in the lab; there is no scheduled backup job

- **Accounts:** no password reset or email verification yet, and administrators pass invitation links on themselves. One sign-in per organisation. Licence numbers are checked by a person, not automatically

## Not started
- MongoDB event archive (chosen over Cassandra: events are read by entity, trace and time, which suits secondary indexes, and it needs far less memory on a laptop)
- Spark, Hadoop and their comparison
- Distributed-systems labs: 2PC, Saga, Raft simulation, Redis locks with fencing tokens, network partitions
- State partitioning and Citus comparison; MVCC and VACUUM experiments
- Grafana dashboards, OpenTelemetry, wider scripted chaos tests

## Next, in order
1. Distributed-systems labs with `DDS_REPORT.md`
2. MongoDB archive
3. Spark, then the Hadoop comparison
4. Observability
