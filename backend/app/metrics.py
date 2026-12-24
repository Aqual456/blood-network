from prometheus_client import Counter, Gauge, Histogram

HTTP = Histogram("bn_http_request_seconds", "Request latency", ["method", "route", "status"],
                 buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))  # fmt: skip
AUTH_FAIL = Counter("bn_auth_failures_total", "Failed logins")
DB_RETRIES = Counter("bn_db_retries_total", "Transactions retried", ["sqlstate"])
CLAIMS = Counter("bn_reservation_attempts_total", "Reservation attempts", ["outcome"])
CLAIM_TIME = Histogram("bn_reservation_seconds", "Match + reserve transaction time")
OUTBOX_PENDING = Gauge("bn_outbox_pending", "Unpublished outbox events")
OUTBOX_PUBLISHED = Counter("bn_outbox_published_total", "Events published", ["topic"])
MESSAGES = Counter("bn_messages_total", "Messages by outcome", ["outcome"])
PROJECTED = Counter("bn_events_projected_total", "Events consumed", ["outcome"])
