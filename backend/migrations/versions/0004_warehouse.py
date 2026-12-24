"""analytical star schema (dw), ETL bookkeeping and forecasts"""

from alembic import op

revision = "0004"
down_revision = "0003"

UP = """
CREATE SCHEMA dw;
CREATE TABLE dw.dim_date (date_key int PRIMARY KEY, day date NOT NULL UNIQUE, year int NOT NULL, month int NOT NULL, month_start date NOT NULL, iso_dow int NOT NULL, is_weekend boolean NOT NULL);
INSERT INTO dw.dim_date SELECT to_char(d,'YYYYMMDD')::int, d::date, extract(year FROM d), extract(month FROM d), date_trunc('month',d)::date, extract(isodow FROM d), extract(isodow FROM d)>5
  FROM generate_series('2024-01-01'::timestamp,'2032-12-31','1 day') d;
CREATE TABLE dw.dim_blood_group (blood_group_key smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, label text NOT NULL UNIQUE);
INSERT INTO dw.dim_blood_group (label) SELECT unnest(ARRAY['O+','O-','A+','A-','B+','B-','AB+','AB-']);
CREATE TABLE dw.dim_district (district_key int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, district_id int NOT NULL UNIQUE, name text NOT NULL, state_name text NOT NULL);
CREATE TABLE dw.dim_hospital (hospital_key int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, hospital_id uuid NOT NULL UNIQUE, name text NOT NULL, district_key int NOT NULL REFERENCES dw.dim_district);
-- Grain: one row per blood request.
CREATE TABLE dw.fact_requests (
  request_id uuid PRIMARY KEY, date_key int NOT NULL REFERENCES dw.dim_date, blood_group_key smallint NOT NULL REFERENCES dw.dim_blood_group,
  district_key int NOT NULL REFERENCES dw.dim_district, hospital_key int NOT NULL REFERENCES dw.dim_hospital, component text NOT NULL,
  requested_quantity int NOT NULL, fulfilled_quantity int NOT NULL, unfulfilled_quantity int NOT NULL,
  response_time_seconds double precision, request_status text NOT NULL,
  CHECK (requested_quantity = fulfilled_quantity + unfulfilled_quantity));
CREATE INDEX fact_date_ix ON dw.fact_requests (date_key) INCLUDE (blood_group_key, district_key, component, requested_quantity, unfulfilled_quantity);
CREATE TABLE dw.etl_run (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, watermark timestamptz NOT NULL, rows_upserted int NOT NULL, duration_ms int NOT NULL, finished_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE dw.forecast_run (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, as_of date NOT NULL, model text NOT NULL, dispersion float8 NOT NULL, evaluation jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE TABLE dw.forecast (run_id bigint NOT NULL REFERENCES dw.forecast_run, district_key int NOT NULL REFERENCES dw.dim_district, blood_group_key smallint NOT NULL REFERENCES dw.dim_blood_group,
  day date NOT NULL, expected_units float8 NOT NULL CHECK (expected_units>=0), PRIMARY KEY (run_id,district_key,blood_group_key,day));
CREATE INDEX blood_request_updated_ix ON bn.blood_request (updated_at);
GRANT USAGE ON SCHEMA dw TO bn_app; GRANT SELECT,INSERT ON ALL TABLES IN SCHEMA dw TO bn_app;
GRANT UPDATE ON dw.dim_district,dw.dim_hospital,dw.fact_requests TO bn_app;
"""


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(UP)


def downgrade() -> None:
    op.execute("DROP SCHEMA dw CASCADE")
    op.execute("DROP INDEX bn.blood_request_updated_ix")
