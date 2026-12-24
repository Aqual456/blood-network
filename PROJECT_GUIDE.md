# Project guide

Which file does what, why it was built this way, what else was possible, and what could be better.

**Contents:** [1. The idea in one minute](#1-the-idea-in-one-minute) · [2. Technologies](#2-technologies) · [3. Which file does what](#3-which-file-does-what) · [4. Decisions, alternatives and trade-offs](#4-decisions-alternatives-and-trade-offs) · [5. Better approaches](#5-better-approaches) · [6. Mistakes that taught us something](#6-mistakes-that-taught-us-something)

---

## 1. The idea in one minute

A bag of blood can go to one patient. If two hospitals ask at the same instant, ordinary code reads "available" twice and promises the bag twice. Everything here is built around preventing that, and proving it.

What happens when a hospital presses **Reserve**:

1. The **website** sends the request to the **API** with a one-time key, so a double click counts once.
2. The API opens **one database transaction** and calls `claim_units`.
3. **PostgreSQL** ranks nearby compatible units, locks the best ones and marks them reserved. A rival hospital skips the locked units and gets the next best.
4. The same transaction writes an **event** to an outbox table. Either both are saved or neither is.
5. The **worker** sends the event through **Kafka**, updates the activity feed and queues messages.
6. The **command centre** updates live, and **n8n** emails the blood bank.

Steps 1 to 4 decide who gets the blood. Steps 5 and 6 only tell people about it. If Kafka or n8n is down, reservations still work.

## 2. Technologies

| Part | Technology | What it does here | Why this one |
|---|---|---|---|
| Database | **PostgreSQL 16** | All data and every safety rule | Row locks, partial unique indexes and row-level security in one place |
| Location | **PostGIS 3.4** | "Banks within 120 km" through a spatial index | Runs inside the same transaction as the reservation |
| API | **Python 3.12, FastAPI** | Endpoints, validation, live stream | Async, typed, and writes its own API documentation |
| Database access | **SQLAlchemy Core, asyncpg, psycopg 3** | Runs hand-written SQL | We need exact control over locks |
| Migrations | **Alembic** | Versioned database changes | Repeatable on any computer |
| Events | **Apache Kafka 3.9** (KRaft) | Carries events between parts | Keeps events, replays them, keeps order per key |
| Login limits | **Redis 7** | Counts sign-in attempts across API copies | Fast, and safe to lose |
| Automation | **n8n 2** | Turns messages into emails | The flow is visible and can be changed without code |
| Test inbox | **Mailpit** | Catches every email locally | Nothing can reach a real person by accident |
| Forecast | **NumPy** | Six demand models and their scoring | Small enough to read and explain |
| Website | **Next.js 16, React 19, TypeScript** | All pages | Types catch mistakes before they run |
| Styling | **Tailwind CSS 4** | Black and pearl design | One set of colour tokens, inverted for pearl areas |
| Graphics | **WebGL**, own shader | The moving blood cells | No 3D library to download |
| Map | **Leaflet**, Natural Earth coastline | Live map | Works offline, needs no API key |
| Security | **Argon2id, JWT, AES-256-GCM** | Passwords, sessions, donor phone numbers | Current standard choices |
| Observability | **structlog, prometheus-client** | JSON logs, `/metrics` | Ready for Prometheus, which is not set up yet |
| Tests | **pytest, Ruff** | 122 tests, code checks | Run against a real database, not a fake one |
| Running it | **Docker Compose** | Starts every service together | One command on any computer |

## 3. Which file does what

### Main folder
| File | Purpose |
|---|---|
| `start.bat`, `stop.bat` | Start everything; stop and keep the data |
| `run-tests.bat` | All automated tests in a temporary container |
| `test-live.bat` | Stops Kafka and n8n for real and checks nothing is lost |
| `install-docker.bat` | Installs Docker on drive D: after checking its signature |
| `docker-compose.yml` | Core: database, Redis, API, worker, website |
| `docker-compose.kafka.yml` | Adds Kafka |
| `docker-compose.messaging.yml` | Adds n8n and the inbox |
| `.env.example` | Settings you can override, with instructions for making secrets |
| `.github/workflows/ci.yml` | Automatic checks on GitHub (not run yet) |

### Backend: `backend/app`
| File | Purpose |
|---|---|
| `main.py` | Starts the API, sets security headers and size limits, health checks |
| `config.py` | Every setting in one place; refuses development secrets in production |
| `db.py` | One transaction = one caller identity, so users never mix |
| `deps.py` | Checks who is calling, their role, and that the account is still active |
| `security.py` | Passwords, tokens, rate limits, encryption |
| `errors.py` | Turns database errors into clear answers |
| `log.py`, `metrics.py` | Structured logs; counters |
| `seed.py` | Creates the demo data: 1,000 hospitals, 160 banks, about 74,000 units |
| `domain/compatibility.py` | Blood group rules. Pure functions, no database |
| `api/auth.py` | Sign in, sign up, approval, invitations |
| `api/care.py` | Hospital and blood bank actions |
| `api/ops.py` | Command centre: map, feed, drills, messages, checks, audit |
| `api/analytics.py` | Warehouse and forecast |
| `services/reservations.py` | **The heart:** request, reserve, confirm, dispatch, cancel |
| `services/outbox.py` | Saves an event inside the business transaction |
| `services/retry.py` | Repeats a whole transaction after a deadlock |
| `services/live.py` | Sends the feed to browsers |
| `services/messages.py` | Who is told what; reliable delivery through n8n |
| `services/simulation.py` | Emergency drills through the real engine |
| `services/traffic.py` | Continuous synthetic traffic |
| `analytics/etl.py` | Loads the warehouse a little every minute |
| `analytics/models.py` | Six forecasting models and their fair comparison |
| `analytics/forecast.py` | Next 7 days and the chance of a shortage |
| `workers/main.py` | Background process: outbox to Kafka, consumer, lapsed holds, loads, messages |
| `workers/projector.py` | Applies each event once to the activity feed |

### Database: `backend/migrations/versions`
| File | Purpose |
|---|---|
| `0001_core.sql`, `0001_core.py` | Tables, indexes, triggers, access rules and `claim_units`, the function that locks blood |
| `0002_proving_ground.py` | Marks test organisations so they never distort figures |
| `0003_accounts.py` | Account states and invitations |
| `0004_warehouse.py` | Star schema and forecast tables |
| `0005_messages.py` | Message queue |

### Experiments: `backend/labs`
| File | Shows |
|---|---|
| `race.py` | Double booking happening, then prevented |
| `deadlock.py` | A deadlock: detected, recovered from, prevented |
| `perf.py` | Three slow queries before and after |
| `load.py` | How many requests one API process handles |
| `failover.py` | Losing a database server; restoring to a point in time |
| `kafka_live.py`, `messages_live.py` | Real outages of Kafka and n8n |
| `checks.py` | The 23 checks behind the Proving ground page |

### Tests: `backend/tests`
One file per subject: `reservations`, `security`, `accounts`, `events`, `kafka`, `messages`, `analytics`, `compatibility`, `checks`, `labs`. `conftest.py` prepares the database and re-checks its rules after each integration test.

### Website: `frontend`
| File | Purpose |
|---|---|
| `app/page.tsx` | Landing page |
| `app/login`, `signup`, `invite` | Getting in |
| `app/command` | Live map, feed, drills, race |
| `app/proving-ground`, `messages`, `forecast`, `shortages`, `accounts`, `audit` | One administrator page each |
| `app/hospital`, `app/bank` | The two working desks |
| `app/layout.tsx`, `template.tsx` | Shared background; page-change curtain |
| `app/globals.css` | Colours, type, motion |
| `components/cells.tsx` | The living background |
| `components/shell.tsx` | Navigation, page titles, menu |
| `components/play.tsx` | Scroll story, race game, ribbon, pointer dot |
| `components/ui.tsx` | Buttons, fields, tables, loading |
| `components/live-map.tsx`, `pulse.tsx`, `motion.tsx` | Map; live charts; moving numbers |
| `lib/api.ts` | The only file that talks to the API |
| `public/land.json` | Coastline for the offline map |

### Infrastructure: `infra`
| File | Purpose |
|---|---|
| `postgres/01-init.sql` | Two database users: an owner, and a restricted one for the app |
| `n8n/workflow.json`, `start.sh` | The message workflow, loaded and published at each start |

## 4. Decisions, alternatives and trade-offs

### Preventing double booking: row locks
- **We did:** `SELECT … FOR UPDATE SKIP LOCKED` in one transaction, plus a unique index that allows one live claim per unit.
- **Why:** rivals do not wait in a queue; they take the next best unit. The index protects even if our code has a bug.
- **Not chosen:**
  - *Read, then write*, even inside a transaction. Our lab double-books about 120 of 200 units this way.
  - *Optimistic locking* (try, fail, retry). With many hospitals after the same few units, most attempts fail and repeat.
  - *SERIALIZABLE isolation*. Safe, but adds retries. All our rules already sit on a locked row or a unique index.
  - *Redis lock*. A second system that can expire or disagree with the database.
- **Trade-off:** the core logic lives in SQL, which fewer people read comfortably. Under heavy load a hospital may get the second-best unit instead of waiting for the best.

### One application and a worker, not microservices
- **Why:** ranking and reserving must share a transaction. Splitting them would replace a row lock with a distributed protocol.
- **Trade-off:** the parts are deployed together, and one database is the limit for writes.
- **Split when:** separate teams need separate releases, or one part needs very different scaling.

### PostgreSQL, not a NoSQL database
- **Why:** the hard problem is several rows changing together under competition, exactly what relational transactions are for.
- **Not chosen:** *MongoDB* has transactions but lacks this combination of skip-locking, constraints and row-level security. *Cassandra* favours availability over the strict agreement we need.
- **Trade-off:** writes scale up on one server before they scale out.

### Events: transactional outbox and Kafka
- **We did:** save the event with the business change, publish afterwards, ignore repeats at the consumer.
- **Not chosen:** *write to both* the database and Kafka. A crash in between loses an event or announces something that never happened.
- **Why Kafka, not RabbitMQ or Redis Streams:** events stay available for replay and later consumers. For today's load, RabbitMQ or even PostgreSQL alone would be enough. Kafka is here because the project brief asked for it and it is worth learning, and the system runs without it.
- **Trade-off:** a broker with a 512 MB memory heap to run, and delivery is *at least once*, so consumers must handle repeats. We do **not** claim exactly-once from end to end.

### Live updates: server-sent events
- **Why:** updates go one way, from server to browser, and the browser reconnects by itself. PostgreSQL `NOTIFY` reaches every copy of the API.
- **Not chosen:** *WebSockets*, two-way and more to manage. *Polling*, slower and wasteful, though the figures on the page do use it because they change slowly.
- **Trade-off:** each open command centre keeps a connection.

### Ranking: distance bands, then expiry
- **Why:** exact distances almost never tie, so sorting by distance first would mean expiry never matters and older blood is wasted.
- **Trade-off:** a unit a few kilometres further may be chosen because it expires sooner. Critical cases use narrow bands, starting at 5 km.
- **Limit:** distance is a straight line, not road time.

### Security in the database as well
- **We did:** row-level security, a restricted database user, and an audit log the application can add to but not change.
- **Why:** if a developer forgets a filter, the database still hides other hospitals' data.
- **Trade-off:** every query carries a caller identity, and debugging is harder. It guards against mistakes, not against someone who controls the application's database account.

### Sessions: short token and rotating cookie
- **Why:** the 15-minute token limits damage if stolen. The refresh cookie cannot be read by scripts, and reusing an old one ends the session.
- **Trade-off:** we still check the account's status, cached for 5 seconds, so a suspended user is out in seconds. That gives up part of the benefit of stateless tokens.

### Messages: own queue and n8n
- **Why:** calling n8n directly from a reservation would make blood wait for email. The queue survives outages, sends emergencies first, and stops calling a service that is down.
- **Not chosen:** *sending email from Python*. Fewer parts, but changing the flow would need a developer.
- **Trade-off:** one more service, and a lost confirmation can send an email twice.

### Warehouse: a star schema in the same PostgreSQL
- **Why:** about 220,000 requests load in seconds. A separate system would add cost and no speed.
- **Not chosen yet:** *Spark, Hadoop, ClickHouse*. They pay off with data that does not fit one server.
- **Trade-off:** heavy reports share the server with live work.

### Forecast: simple models, tested fairly
- **We did:** compare six models on past weeks they had not seen, against a plain 28-day average.
- **Result:** average weekly error 5.77 units against 6.16, about 6% better. Modest, and the data is synthetic.
- **Not chosen:** *deep learning or Prophet*. Harder to explain, with little reason to expect better results on data we generated.
- **Trade-off:** no holidays, weather or outbreaks. The winning model was added after an early look at the results, so its lead is slightly flattering.

### Raw SQL, not a full ORM
- **Why:** lock order and index use must be visible and exact.
- **Trade-off:** more SQL to write, and the editor cannot check it. Tests on a real database make up for that.

### Website: own graphics, one shared background
- **Why:** a small shader avoids a 3D library. One canvas serves every page and stops drawing when it is off screen.
- **Trade-off:** shader code is hard to maintain, and large titles take space from data. With WebGL missing the background is plain black; with reduced motion set, it stands still.

### Docker Compose, not Kubernetes
- **Why:** one computer, one command.
- **Trade-off:** no automatic scaling, no replacement server, no updates without a pause.

## 5. Better approaches

What we would change, most valuable first.

| Now | Better | When it matters |
|---|---|---|
| One database server, no automatic failover | Synchronous replica with Patroni. Our lab shows 0 lost commits with synchronous copies, against 12 to 17 without, for slower commits | Before any real use |
| No scheduled backups | Continuous archiving with pgBackRest and regular restore tests | Before any real use |
| Straight-line distance | Road travel time from a routing engine such as OSRM | Real dispatch decisions |
| One sign-in per organisation | A login per person, with two-factor sign-in | Real accountability |
| Licence checked by a person | Automatic check with the licensing authority, if it offers one | Many sign-ups |
| Metrics only exposed | Prometheus, Grafana, alerts and tracing | Running it for others |
| Browser tests were run during development but are not in this folder | A Playwright suite in the repository and in CI | More than one developer |
| The outbox relay keeps a database transaction open while Kafka answers | Lease rows and release the transaction first, as the message queue already does; or Debezium | High event volume |
| Python code reads JSON schemas by agreement | Schema registry with compatibility checks | More teams reading events |
| All requests in one table | Partition by month, archive old months | Tens of millions of rows |
| One server for all states | Citus or a database per region. Requests across regions then need a Saga | Load beyond one server |
| Units ranked for one request at a time | Solve many requests together as an optimisation problem | Large shortages, where first come is not always fairest |

If this were a real product rather than a learning project, the simplest good version would **leave out Kafka** at first. The outbox and PostgreSQL already do the job at this size.

## 6. Mistakes that taught us something

| What went wrong | Lesson |
|---|---|
| A hospital was told "no stock" because rivals had briefly locked the few units it looked at | Look at a few first, then at everything, before saying no |
| A helper function hid its details from PostgreSQL and forced a full table scan | Measure plans; small SQL choices matter |
| The load test seemed to show the API slowing down; the test program was the bottleneck | Check the measuring tool before the system |
| The first Kafka speed test sent identical messages, which compress to almost nothing | Test data must look like real data |
| A page-change animation could stay stuck over the whole screen | Decoration must never be able to block work |
| The pointer dot sat 80 pixels from the pointer because of a leftover style | Automated tests did not look for it; a person noticed at once |
