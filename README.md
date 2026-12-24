# Blood Network

**When many hospitals need the same bag of blood at the same moment, exactly one gets it, and the system can prove it.**

Blood Network matches emergency blood requests to nearby stock and holds the units for one patient. It has a live command centre, real-time alerts, a 7-day shortage forecast, and a page that attacks the running system with 23 difficult situations while you watch.

> Synthetic data only. A match means a unit is *eligible to offer*. Crossmatching and clinical verification are always required before transfusion.

## Start

On Windows, double-click **start.bat**, then open http://localhost:3000. First time on a new computer? Read [SETUP.md](SETUP.md).

| Sign in as | Email | Password |
|---|---|---|
| Command centre | admin@bloodnet.example | Demo-Bl00d-Network |
| Hospital | hospital@bloodnet.example | Demo-Bl00d-Network |
| Blood bank | bank@bloodnet.example | Demo-Bl00d-Network |

| Also running | Address | Sign in |
|---|---|---|
| n8n, the workflow that sends messages | http://localhost:5678/workflow/bloodnetwork0001 | same as the command centre |
| Inbox with every email sent | http://localhost:8025 | none |
| API documentation | http://localhost:8000/docs | none |

Emails never leave this computer.

## What it does

- **Hospitals** ask for blood, see ranked matches with the reason for each, and reserve them.
- **Blood banks** manage stock, then confirm and dispatch reservations. Holds nobody confirms lapse after 30 minutes.
- **Administrators** watch the network live, run drills, broadcast emergencies and approve new accounts.
- **Messages** go from the database through n8n to an inbox. If n8n is down they wait, and go out later.
- **Forecast** estimates where red cells may run out in the next 7 days, and shows how wrong it usually is.

## Measured results

| Test | Result |
|---|---|
| 1,000 hospitals race for 200 units | Ordinary code double-books about 120 units. Ours: **0** |
| Kafka stopped while 100 requests arrive | All answered; 200 waiting events delivered afterwards |
| n8n stopped during 15 emergencies | All 15 arrived after it came back |
| Nearby-stock query | 4.30 ms → 0.76 ms after optimisation |
| Automated tests | 122 pass |

Conditions and limits are in the [performance report](docs/PERFORMANCE_REPORT.md).

## Ten-minute demo

1. **Command centre:** set Live traffic to **Surge**, then **Simulate emergency**. Watch the map, the feed and the background.
2. **Race 1,000 hospitals for 200 units**, on the same page. Compare ordinary code with ours.
3. **Proving ground:** run all 23 checks.
4. **Messages:** send a broadcast with the inbox open beside it.
5. **Forecast:** pick a risk level and a state, then read "How far off is it?".
6. In a private window, sign in as the **hospital**, request blood and reserve. Then sign in as the **blood bank**, confirm and dispatch.
7. **Audit log:** select a trace to follow that action through every table.
8. **Command centre → Reset simulated data.**

## Not built yet

Spark, Hadoop, a MongoDB archive, Grafana dashboards, and labs for two-phase commit, Saga, Raft and Redis locks. [STATUS](docs/STATUS.md) lists what is finished, partial and missing. Read it before claiming a feature.

## Documents

| File | Read it for |
|---|---|
| [SETUP.md](SETUP.md) | Installing, starting, testing, fixing problems |
| [PROJECT_GUIDE.md](PROJECT_GUIDE.md) | What each file does, why it was built this way, trade-offs, technologies |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Diagrams, data model, the reservation transaction |
| [docs/PERFORMANCE_REPORT.md](docs/PERFORMANCE_REPORT.md) | Measurements |
| [docs/STATUS.md](docs/STATUS.md) | What is finished and what is not |
| [docs/MEDICAL_POLICY.md](docs/MEDICAL_POLICY.md) | Blood compatibility rules and sources |
| [docs/INTERVIEW.md](docs/INTERVIEW.md) | Practice questions |
