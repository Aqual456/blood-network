# Performance report

Measured 24 December 2026. Every number came from a command in this repository. Expect different values on other hardware.

**Laptop** (used unless stated): Intel Core i5-13420H, a Linux VM with 4 virtual CPUs and 3.9 GB memory, PostgreSQL 14.25, PostGIS 3.2, Python 3.12. Database, API, worker and load generator all share those 4 CPUs.
**Cloud:** 2 virtual CPUs, 7.8 GB memory, PostgreSQL 16, PostGIS 3.4, Python 3.13.
**Data:** 1,000 hospitals, 160 blood banks, 73,722 units, 222,955 requests, seed 42.

## Double booking: 1,000 hospitals, 200 units
`python -m labs.race`, three runs. Each request is one transaction, with 0 to 3 ms of work between read and write.

| | Told "you have it" | Units double-booked | Promised blood that did not exist |
|---|---|---|---|
| Read, then write | 1,000 | 118 to 120 | 880 to 882 |
| Lock, then write | 200 | **0** | **0** |

The race lab uses its own simplified tables. The real reservation path is covered by `test_many_hospitals_few_units_zero_double_booking`: 200 simultaneous requests for 60 units, three rounds, zero double bookings and no unit left unsold.

## Query optimisation
`python -m labs.perf`: median of 30 runs, warm cache, parallel query off. Both versions must return identical rows.

| Query | Before | After | Pages read | What changed |
|---|---|---|---|---|
| Nearby eligible stock | 4.30 ms | 0.76 ms (5.7x) | 2,608 → 365 | GiST radius search; the first few units per bank and group from a partial index already in expiry order |
| Units about to expire | 5.28 ms | 0.06 ms (88x) | 1,505 → 106 | Partial index on expiry, live stock only |
| Monthly unmet demand | 14.49 ms | 0.31 ms (47x) | 4,014 → 13 | Date range plus covering partial index |

Rewriting the monthly query without the index gained only 1.1x (cloud).

## Deadlocks
`python -m labs.deadlock`: 5 rounds of two transactions locking two units in opposite order.

| Approach | Committed | Deadlocks | Time |
|---|---|---|---|
| Detection only | 5 of 10 | 5 | 5.2 s |
| Bounded retry with jitter | 10 of 10 | 5 | 5.2 s |
| Consistent lock order | 10 of 10 | 0 | 0.12 s |

## API load
`python -m labs.load`: create a request, then reserve. 10 s per step, one API process, all users in one city.

| Users | Requests/s | Reserve p50 | p95 | p99 | Errors |
|---|---|---|---|---|---|
| 1 | 80 | 18 ms | 22 ms | 29 ms | 0 |
| 20 | 298 | 69 ms | 103 ms | 162 ms | 0 |
| 100 | 335 | 291 ms | 644 ms | 898 ms | 0 |

One API process levels off near 300 requests/s here; beyond that, waiting time grows. All integrity checks passed afterwards. These are short runs, not an endurance test.

Two mistakes found on the way:
- An earlier version showed throughput *falling* at 100 users. The single-process load generator was using 90% of a core. It now splits users across processes.
- One 100-user run lost 2 of 1,443 requests to closed connections, and an earlier run failed the same way. Raising the server keep-alive from 5 s to 75 s was followed by three clean runs. That fits a keep-alive race but does not prove it.

## Replication, failover, recovery
`python -m labs.failover`: one primary, two replicas, a simulated 20 ms link, primary killed with SIGKILL. Ranges over 8 consecutive runs.

| | Asynchronous | Synchronous (any 1 of 2) |
|---|---|---|
| Confirmed commits lost (RPO) | **12 to 17** | **0** |
| Outage seen by the client (RTO) | 0.65 to 0.67 s | 0.65 to 0.67 s |
| Median commit time | 1.4 ms | 43 to 44 ms |

The outage is short because a script on the same machine detects the failure and promotes a replica at once. With a person deciding, expect minutes. There is no automatic failover or fencing.

**Point-in-time recovery:** after a full `DELETE`, all 250,000 rows came back, including 50,000 written after the backup. Backup 1.2 to 1.3 s, restore 0.4 to 0.5 s.

## Real Kafka and n8n
`test-live.bat` on the Windows laptop, Docker Desktop, one Kafka broker, 24 December 2026. Each service was really stopped while work continued.

| Check | Result |
|---|---|
| 150 requests, normal operation | 300 of 300 events in Kafka, each once in the read model |
| Kafka stopped, 100 requests | 100 answered in 1.0 s; 200 events waited in the outbox |
| Kafka back | 200 of 200 delivered in order per key; outbox empty 4.3 s after the check began |
| 5 duplicate deliveries, 1 malformed message | Counted once; sent to the dead-letter topic |
| 20 emergencies through n8n | 20 emails, all within 1.2 s |
| n8n stopped, 15 emergencies | 15 waited; all 15 arrived 25.3 s after the check began, most of it n8n starting |
| Short burst, 50,000 different events of 564 bytes | Written at 278,000/s (`acks=all`, one broker), read at 879,000/s, from memory on the same machine. Not a sustained rate |

The first throughput figure was thrown away: it sent identical messages with compression on and started the read timer late, which showed 1,553,000 reads/s.

## Forecast
Synthetic demand, 221,804 requests, 6 test weeks, weekly units per district and blood group.

| | In use: pooled, weekday pattern, national trend | Baseline: 28-day average |
|---|---|---|
| MAE | 5.77 | 6.16 |
| RMSE | 10.45 | 11.23 |
| Bias | +1.72 | +1.79 |
| National daily error | 6.4% | 9.5% |

The 80% range held 84% of the time. The gain is modest (6% lower MAE). The trend model was added after seeing early test results, so its lead is slightly flattering. The demand generator is ours: this shows the method works, not that real demand is predictable.

## Not measured
NoSQL, Spark and Hadoop. See [STATUS](STATUS.md).
