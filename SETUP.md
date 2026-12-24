# Setup

Everything runs in Docker. You do not need Python, Node or PostgreSQL.

## 1. Before you start

- Windows 10 or 11, 64-bit, with virtualisation on. Check in Task Manager → Performance → CPU: "Virtualization: Enabled". It was tested on Windows 11.
- At least 8 GB of free memory is comfortable. With all services running, Docker used about 7 GB on the test laptop.
- About 10 GB of free disk space, and internet for the first start.

## 2. Install Docker (once)

Already have Docker Desktop? Go to step 3.

1. Double-click **install-docker.bat**. It downloads Docker Desktop from docker.com, checks Docker's signature and installs it on **drive D:**. No drive D:? Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) the normal way instead.
2. Press **Yes** when Windows asks for permission.
3. Open Docker Desktop once and accept its terms. Restart the computer if it asks you to.

## 3. Start

Double-click **start.bat**. The first start downloads about 4 GB and can take 10 minutes or more. Later starts take about a minute. The site opens by itself when it is ready.

| Page | Address | Email | Password |
|---|---|---|---|
| Blood Network | http://localhost:3000 | admin@bloodnet.example | Demo-Bl00d-Network |
| n8n | http://localhost:5678 | admin@bloodnet.example | Demo-Bl00d-Network |
| Inbox | http://localhost:8025 | none | none |

Use `hospital@` or `bank@` instead of `admin@` to see the other two sides.

**Stop:** double-click **stop.bat**. Your data is kept.

**Mac or Linux:**

```
export COMPOSE_FILE=docker-compose.yml:docker-compose.kafka.yml:docker-compose.messaging.yml
docker compose up -d --build --wait web worker kafka n8n mailpit
```

**Low on memory?** `docker compose up -d --build` without the two extra files runs only the core. Kafka and n8n are then off, and the pages say so.

## 4. Test

| Double-click | What it does | Result file |
|---|---|---|
| **run-tests.bat** | 122 automated tests, on a separate test database | test-log.txt |
| **test-live.bat** | Stops Kafka and n8n for real while work goes on | live-test-log.txt |

The page **Proving ground** also runs 23 checks on the live system.

## 5. Useful commands

Run these in the project folder. In Command Prompt, first run
`set COMPOSE_FILE=docker-compose.yml;docker-compose.kafka.yml;docker-compose.messaging.yml`

| Task | Command |
|---|---|
| See what is running | `docker compose ps` |
| Read the logs | `docker compose logs --tail 100 api worker` |
| Race lab, deadlock lab | `docker compose exec api python -m labs.race` (or `labs.deadlock`) |
| Query lab, with plans | `docker compose exec api python -m labs.perf --plans` |
| Load test | `docker compose exec api python -m labs.load --users 100` |
| Open the database | `docker compose exec db psql -U postgres bloodnet` |
| **Erase everything** and create new demo data | `docker compose run --rm setup python -m app.seed --reset` |

The last command deletes every account, request and message you created.

## 6. Problems

| You see | Do this |
|---|---|
| "Docker did not start within 4 minutes" | Open Docker Desktop, read its message, then run start.bat again |
| "Something went wrong" | Open **start-log.txt**. The reason is near the end |
| "port is already allocated" | Another program uses 3000, 8000, 5433, 5678, 8025 or 9092. Close it |
| The page looks old after an update | Press Ctrl+Shift+R |
| "n8n is not running" on Messages | Run start.bat; it includes n8n |
| Signed out by itself | Sign in again. A session lasts at most 7 days without use |
| "Too many attempts" at sign-in | Wait one minute |

## 7. Changing the code

Edit a file, then run **start.bat** again. It rebuilds only what changed and keeps your data.

For faster feedback on Linux or WSL, with Python 3.12+ and Node 22+:

```
docker compose up -d db
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
export BN_DSN=postgresql://bn_app:bn_app_dev@localhost:5433/bloodnet
export BN_OWNER_DSN=postgresql://bn_owner:bn_owner_dev@localhost:5433/bloodnet
alembic upgrade head && python -m app.seed --if-empty
uvicorn app.main:app --port 8000 --reload        # terminal 1
python -m app.workers.main                       # terminal 2, same folder and variables
cd ../frontend && npm ci && npm run dev          # terminal 3
```

Running Python directly on Windows is not tested. Use Docker or WSL there.

- Tests: `BN_TEST_HOST=localhost:5433 pytest -q` in `backend`.
- Failover lab: `python -m labs.failover` on Linux or WSL, not as root, with the PostgreSQL server programs installed. It uses its own temporary databases.
- Change the database only by adding a new file in `backend/migrations/versions`. Never edit one that has already run.

## 8. Before real use

This is a demonstration. Outside your own computer you would need at least:

1. Your own secrets in `.env` (copy `.env.example`), with `BN_ENV=production`. The API then refuses to start with the built-in development secrets.
2. New database passwords, a new n8n key and a new n8n owner password. The ones in this repository are public.
3. HTTPS, with `BN_COOKIE_SECURE=true` passed to the API.
4. Scheduled backups, and a tested restore.
5. Review of the matching rules by a transfusion-medicine specialist.
