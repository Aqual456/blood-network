-- Blood Network core schema. Runs as the owner role (bn_owner).
-- Lock order used by EVERY write path: blood_request -> reservation -> blood_unit (ascending id).
CREATE SCHEMA bn;

CREATE TYPE bn.abo_group        AS ENUM ('O','A','B','AB');
CREATE TYPE bn.rhd_type         AS ENUM ('POS','NEG');
CREATE TYPE bn.component_type   AS ENUM ('WHOLE_BLOOD','RED_CELLS','PLATELETS','PLASMA','CRYO');
CREATE TYPE bn.unit_status      AS ENUM ('AVAILABLE','RESERVED','DISPATCHED','EXPIRED','DISCARDED');
CREATE TYPE bn.request_status   AS ENUM ('OPEN','PARTIALLY_RESERVED','RESERVED','FULFILLED','UNMET','MANUAL_REVIEW','CANCELLED');
CREATE TYPE bn.reservation_status AS ENUM ('HELD','CONFIRMED','DISPATCHED','RECEIVED','CANCELLED','EXPIRED');
CREATE TYPE bn.severity         AS ENUM ('ROUTINE','URGENT','CRITICAL');
CREATE TYPE bn.compat_verdict   AS ENUM ('IDENTICAL','COMPATIBLE','REVIEW');
CREATE TYPE bn.user_role        AS ENUM ('HOSPITAL','BLOOD_BANK','ADMIN');

-- ---------- reference and directory ----------
CREATE TABLE bn.district (
  id int PRIMARY KEY, name text NOT NULL, state_code char(2) NOT NULL, state_name text NOT NULL,
  centroid geography(Point,4326) NOT NULL, UNIQUE (state_code, name));

CREATE TABLE bn.hospital (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
  district_id int NOT NULL REFERENCES bn.district, location geography(Point,4326) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX hospital_district_ix ON bn.hospital (district_id);

CREATE TABLE bn.blood_bank (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
  district_id int NOT NULL REFERENCES bn.district, location geography(Point,4326) NOT NULL,
  is_operational boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX blood_bank_location_gix ON bn.blood_bank USING gist (location);

CREATE TABLE bn.app_user (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL, password_hash text NOT NULL, role bn.user_role NOT NULL,
  hospital_id uuid REFERENCES bn.hospital, blood_bank_id uuid REFERENCES bn.blood_bank,
  is_active boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT user_org_matches_role CHECK (
    (role='HOSPITAL'   AND hospital_id IS NOT NULL AND blood_bank_id IS NULL) OR
    (role='BLOOD_BANK' AND blood_bank_id IS NOT NULL AND hospital_id IS NULL) OR
    (role='ADMIN'      AND hospital_id IS NULL AND blood_bank_id IS NULL)));
CREATE UNIQUE INDEX app_user_email_uq ON bn.app_user (lower(email));

CREATE TABLE bn.refresh_token (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id uuid NOT NULL REFERENCES bn.app_user,
  family_id uuid NOT NULL, token_hash bytea NOT NULL UNIQUE,
  expires_at timestamptz NOT NULL, used_at timestamptz, revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX refresh_token_family_ix ON bn.refresh_token (family_id);

-- Phone numbers: AES-256-GCM. The AAD binds ciphertext to its donor row, key_id supports rotation.
CREATE TABLE bn.donor (
  id uuid PRIMARY KEY, blood_bank_id uuid NOT NULL REFERENCES bn.blood_bank, display_name text NOT NULL,
  abo bn.abo_group NOT NULL, rhd bn.rhd_type NOT NULL,
  phone_ciphertext bytea NOT NULL, phone_nonce bytea NOT NULL CHECK (octet_length(phone_nonce)=12),
  phone_key_id text NOT NULL, phone_last2 char(2) NOT NULL);
CREATE INDEX donor_bank_ix ON bn.donor (blood_bank_id);

-- Absence of a row means INCOMPATIBLE.
CREATE TABLE bn.compatibility_rule (
  component bn.component_type, recipient_abo bn.abo_group, recipient_rhd bn.rhd_type,
  unit_abo bn.abo_group, unit_rhd bn.rhd_type, verdict bn.compat_verdict NOT NULL,
  PRIMARY KEY (component, recipient_abo, recipient_rhd, unit_abo, unit_rhd));

-- ---------- inventory ----------
CREATE TABLE bn.blood_unit (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  blood_bank_id uuid NOT NULL REFERENCES bn.blood_bank,
  unit_no text NOT NULL, batch_no text NOT NULL,
  abo bn.abo_group NOT NULL, rhd bn.rhd_type NOT NULL, component bn.component_type NOT NULL,
  collected_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
  storage jsonb NOT NULL DEFAULT '{}'::jsonb,
  status bn.unit_status NOT NULL DEFAULT 'AVAILABLE',
  version int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (blood_bank_id, unit_no), CHECK (expires_at > collected_at));
-- Partial: only sellable stock is ever searched, so issued/expired history costs nothing here.
CREATE INDEX blood_unit_match_ix ON bn.blood_unit (blood_bank_id, component, abo, rhd, expires_at) WHERE status='AVAILABLE';
CREATE INDEX blood_unit_expiry_ix ON bn.blood_unit (expires_at) WHERE status IN ('AVAILABLE','RESERVED');

CREATE FUNCTION bn.blood_unit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='INSERT' THEN
    IF NEW.status <> 'AVAILABLE' AND current_setting('bn.seeding', true) IS DISTINCT FROM 'on' THEN
      RAISE EXCEPTION 'new units must start AVAILABLE' USING ERRCODE='BN001';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.status <> OLD.status THEN
    IF NOT ((OLD.status='AVAILABLE' AND NEW.status IN ('RESERVED','EXPIRED','DISCARDED')) OR
            (OLD.status='RESERVED'  AND NEW.status IN ('AVAILABLE','DISPATCHED','EXPIRED','DISCARDED')) OR
            (OLD.status='EXPIRED'   AND NEW.status='DISCARDED')) THEN
      RAISE EXCEPTION 'illegal unit transition % -> %', OLD.status, NEW.status USING ERRCODE='BN001';
    END IF;
    -- clock_timestamp(), not now(): now() is frozen at transaction start, so a transaction that
    -- waited on a lock could otherwise reserve a unit that expired while it was waiting.
    IF NEW.status IN ('RESERVED','DISPATCHED') AND OLD.expires_at <= clock_timestamp() THEN
      RAISE EXCEPTION 'unit % has expired', OLD.id USING ERRCODE='BN002';
    END IF;
  END IF;
  IF (NEW.abo,NEW.rhd,NEW.component,NEW.blood_bank_id,NEW.collected_at,NEW.expires_at)
     IS DISTINCT FROM (OLD.abo,OLD.rhd,OLD.component,OLD.blood_bank_id,OLD.collected_at,OLD.expires_at) THEN
    RAISE EXCEPTION 'medical identity of a unit is immutable' USING ERRCODE='BN001';
  END IF;
  NEW.version := OLD.version+1; NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$;
CREATE TRIGGER blood_unit_guard BEFORE INSERT OR UPDATE ON bn.blood_unit FOR EACH ROW EXECUTE FUNCTION bn.blood_unit_guard();

-- ---------- requests and reservations ----------
CREATE TABLE bn.simulation_run (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), params jsonb NOT NULL, status text NOT NULL DEFAULT 'RUNNING',
  result jsonb, started_by uuid, created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz);

CREATE TABLE bn.blood_request (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), hospital_id uuid NOT NULL REFERENCES bn.hospital,
  patient_ref text NOT NULL, abo bn.abo_group NOT NULL, rhd bn.rhd_type NOT NULL,
  special_phenotype boolean NOT NULL DEFAULT false,
  component bn.component_type NOT NULL, quantity int NOT NULL CHECK (quantity BETWEEN 1 AND 50),
  reserved_quantity int NOT NULL DEFAULT 0, fulfilled_quantity int NOT NULL DEFAULT 0,
  severity bn.severity NOT NULL, status bn.request_status NOT NULL DEFAULT 'OPEN',
  simulation_id uuid REFERENCES bn.simulation_run, first_reserved_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK (reserved_quantity >= 0 AND fulfilled_quantity >= 0 AND reserved_quantity+fulfilled_quantity <= quantity));
CREATE INDEX blood_request_hospital_ix ON bn.blood_request (hospital_id, created_at DESC, id DESC);
CREATE INDEX blood_request_created_ix ON bn.blood_request (created_at DESC, id DESC);
CREATE INDEX blood_request_active_ix ON bn.blood_request (status) WHERE status IN ('OPEN','PARTIALLY_RESERVED','RESERVED','UNMET','MANUAL_REVIEW');
-- Covering partial index: monthly shortage reports become index-only scans.
CREATE INDEX blood_request_unmet_ix ON bn.blood_request (created_at) INCLUDE (quantity,fulfilled_quantity) WHERE status='UNMET';
CREATE INDEX blood_request_sim_ix ON bn.blood_request (simulation_id) WHERE simulation_id IS NOT NULL;

CREATE TABLE bn.reservation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), request_id uuid NOT NULL REFERENCES bn.blood_request,
  hospital_id uuid NOT NULL REFERENCES bn.hospital, blood_bank_id uuid NOT NULL REFERENCES bn.blood_bank,
  status bn.reservation_status NOT NULL DEFAULT 'HELD', hold_expires_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX reservation_request_ix ON bn.reservation (request_id);
CREATE INDEX reservation_hospital_ix ON bn.reservation (hospital_id, created_at DESC, id DESC);
CREATE INDEX reservation_bank_ix ON bn.reservation (blood_bank_id, created_at DESC, id DESC);
CREATE INDEX reservation_hold_ix ON bn.reservation (hold_expires_at) WHERE status='HELD';

CREATE TABLE bn.reservation_unit (
  reservation_id uuid NOT NULL REFERENCES bn.reservation, unit_id uuid NOT NULL REFERENCES bn.blood_unit,
  verdict bn.compat_verdict NOT NULL, distance_m double precision NOT NULL, released_at timestamptz,
  PRIMARY KEY (reservation_id, unit_id));
-- THE double-booking backstop. Even if every line of application code is wrong,
-- a unit can have at most one unreleased claim.
CREATE UNIQUE INDEX one_live_claim_per_unit ON bn.reservation_unit (unit_id) WHERE released_at IS NULL;

CREATE TABLE bn.idempotency_key (
  scope uuid NOT NULL, key text NOT NULL CHECK (length(key) BETWEEN 8 AND 200),
  request_hash text NOT NULL, response jsonb, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (scope, key));

-- ---------- events ----------
CREATE TABLE bn.outbox_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, event_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
  topic text NOT NULL, event_type text NOT NULL, entity_id uuid NOT NULL, partition_key text NOT NULL,
  correlation_id text NOT NULL, schema_version int NOT NULL DEFAULT 1, payload jsonb NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), published_at timestamptz,
  attempts int NOT NULL DEFAULT 0, last_error text);
CREATE INDEX outbox_unpublished_ix ON bn.outbox_event (id) WHERE published_at IS NULL;

CREATE TABLE bn.processed_event (consumer text, event_id uuid, processed_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (consumer, event_id));
-- CQRS read model, built only by the event consumer.
CREATE TABLE bn.activity_feed (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, event_id uuid NOT NULL UNIQUE, topic text NOT NULL,
  event_type text NOT NULL, entity_id uuid NOT NULL, correlation_id text NOT NULL, payload jsonb NOT NULL,
  is_simulated boolean NOT NULL, occurred_at timestamptz NOT NULL, projected_at timestamptz NOT NULL DEFAULT clock_timestamp());

-- ---------- audit: monthly range partitions, written only by triggers ----------
CREATE TABLE bn.audit_log (
  id bigint GENERATED ALWAYS AS IDENTITY, occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor_id text, actor_role text, action text NOT NULL, entity text NOT NULL, entity_id uuid NOT NULL,
  old_value jsonb, new_value jsonb, request_id text, correlation_id text, reason text,
  PRIMARY KEY (id, occurred_at)) PARTITION BY RANGE (occurred_at);
CREATE TABLE bn.audit_log_default PARTITION OF bn.audit_log DEFAULT;
CREATE INDEX audit_entity_ix ON bn.audit_log (entity_id, occurred_at DESC);
CREATE INDEX audit_time_ix ON bn.audit_log (occurred_at DESC, id DESC);
CREATE FUNCTION bn.ensure_audit_partitions(months_ahead int DEFAULT 3) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=bn,pg_temp AS $$
DECLARE m date;
BEGIN
  FOR i IN 0..months_ahead LOOP
    m := (date_trunc('month', now() AT TIME ZONE 'UTC') + make_interval(months=>i))::date;
    IF to_regclass(format('bn.audit_log_%s', to_char(m,'YYYYMM'))) IS NULL THEN
      EXECUTE format('CREATE TABLE bn.audit_log_%s PARTITION OF bn.audit_log FOR VALUES FROM (%L) TO (%L)',
        to_char(m,'YYYYMM'), m::text||' 00:00+00', (m + interval '1 month')::date::text||' 00:00+00');
    END IF;
  END LOOP;
END $$;
SELECT bn.ensure_audit_partitions();

CREATE FUNCTION bn.ctx(k text) RETURNS text LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('bn.'||k, true),'') $$;
CREATE FUNCTION bn.ctx_org() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT nullif(current_setting('bn.org_id', true),'')::uuid $$;

CREATE FUNCTION bn.audit_status() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=bn,pg_temp AS $$
BEGIN
  IF current_setting('bn.seeding', true)='on' THEN RETURN NULL; END IF;
  IF TG_OP='UPDATE' AND NEW.status = OLD.status THEN RETURN NULL; END IF;
  INSERT INTO bn.audit_log (actor_id,actor_role,action,entity,entity_id,old_value,new_value,request_id,correlation_id,reason)
  VALUES (bn.ctx('user_id'), coalesce(bn.ctx('role'),'SYSTEM'), TG_TABLE_NAME||'.'||lower(NEW.status::text), TG_TABLE_NAME, NEW.id,
    CASE WHEN TG_OP='UPDATE' THEN jsonb_build_object('status',OLD.status) END,
    jsonb_build_object('status',NEW.status), bn.ctx('request_id'), bn.ctx('correlation_id'), bn.ctx('reason'));
  RETURN NULL;
END $$;
-- Reads of personal data are audited too. The caller cannot choose the actor.
CREATE FUNCTION bn.audit_access(p_action text, p_entity text, p_id uuid) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=bn,pg_temp AS $$
  INSERT INTO bn.audit_log (actor_id,actor_role,action,entity,entity_id,request_id,correlation_id,reason)
  VALUES (bn.ctx('user_id'),bn.ctx('role'),p_action,p_entity,p_id,bn.ctx('request_id'),bn.ctx('correlation_id'),bn.ctx('reason')) $$;
CREATE TRIGGER audit_unit AFTER INSERT OR UPDATE ON bn.blood_unit FOR EACH ROW EXECUTE FUNCTION bn.audit_status();
CREATE TRIGGER audit_request AFTER INSERT OR UPDATE ON bn.blood_request FOR EACH ROW EXECUTE FUNCTION bn.audit_status();
CREATE TRIGGER audit_reservation AFTER INSERT OR UPDATE ON bn.reservation FOR EACH ROW EXECUTE FUNCTION bn.audit_status();

-- ---------- matching ----------
-- Distance is compared in BANDS, then FEFO inside a band. Sorting by raw distance first would
-- disable FEFO, because two distances almost never tie.
CREATE FUNCTION bn.distance_bands(s bn.severity) RETURNS float8[] LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE s WHEN 'CRITICAL' THEN ARRAY[5000,15000,30000,60000,120000]
                WHEN 'URGENT'   THEN ARRAY[10000,30000,75000,150000]
                ELSE ARRAY[25000,100000,200000] END::float8[] $$;
-- Minimum useful life left on arrival. Configurable policy, not a clinical standard.
CREATE FUNCTION bn.min_remaining_life(c bn.component_type) RETURNS interval LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE c WHEN 'PLATELETS' THEN interval '6 hours' ELSE interval '24 hours' END $$;

-- No SECURITY DEFINER and no SET here on purpose: either one would stop the planner inlining this
-- function, hide its row counts and force a full scan of blood_unit. Only definer functions call it.
-- p_cap: units read per (bank, group) cell. blood_unit_match_ix returns each cell already in FEFO
-- order, so the top few are enough. NULL reads everything.
CREATE FUNCTION bn.rank_units(p_hospital uuid, p_component bn.component_type, p_abo bn.abo_group, p_rhd bn.rhd_type,
    p_severity bn.severity, p_radius_m float8, p_include_review boolean, p_cap int)
RETURNS TABLE (unit_id uuid, blood_bank_id uuid, verdict bn.compat_verdict, distance_m float8, band int, expires_at timestamptz, unit_abo bn.abo_group, unit_rhd bn.rhd_type, k1 int, k2 int)
LANGUAGE sql STABLE AS $$
  SELECT u.id, n.id, r.verdict, n.d, n.band, u.expires_at, r.unit_abo, r.unit_rhd,
         CASE WHEN p_severity='CRITICAL' THEN n.band ELSE v.rank END, CASE WHEN p_severity='CRITICAL' THEN v.rank ELSE n.band END
    FROM (SELECT x.id, x.d, width_bucket(x.d, bn.distance_bands(p_severity)) AS band
            FROM (SELECT b.id, ST_Distance(b.location,h.location) AS d
                    FROM bn.hospital h JOIN bn.blood_bank b ON ST_DWithin(b.location,h.location,p_radius_m)
                   WHERE h.id=p_hospital AND b.is_operational OFFSET 0) x) n
    JOIN bn.compatibility_rule r ON r.component=p_component AND r.recipient_abo=p_abo AND r.recipient_rhd=p_rhd
         AND (p_include_review OR r.verdict<>'REVIEW')
    CROSS JOIN LATERAL (SELECT CASE r.verdict WHEN 'IDENTICAL' THEN 1 WHEN 'COMPATIBLE' THEN 2 ELSE 3 END AS rank) v
    CROSS JOIN LATERAL (SELECT c.id, c.expires_at FROM bn.blood_unit c
         WHERE c.blood_bank_id=n.id AND c.component=p_component AND c.abo=r.unit_abo AND c.rhd=r.unit_rhd
           AND c.status='AVAILABLE' AND c.expires_at > now()+bn.min_remaining_life(p_component)
         ORDER BY c.expires_at LIMIT p_cap) u
$$;

-- Hospitals call this, never the table: they see ranked matches, not other banks' full stock.
CREATE FUNCTION bn.find_matches(p_request uuid, p_radius_m float8, p_limit int)
RETURNS TABLE (unit_id uuid, blood_bank_id uuid, bank_name text, verdict bn.compat_verdict, distance_m float8, band int, expires_at timestamptz, unit_abo bn.abo_group, unit_rhd bn.rhd_type, lat float8, lon float8)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=bn,public,pg_temp AS $$
DECLARE q bn.blood_request;
BEGIN
  SELECT * INTO q FROM bn.blood_request WHERE id=p_request;
  IF NOT FOUND OR NOT (bn.ctx('role')='ADMIN' OR (bn.ctx('role')='HOSPITAL' AND q.hospital_id=bn.ctx_org())) THEN
    RAISE EXCEPTION 'request not found' USING ERRCODE='BN404'; END IF;
  IF q.special_phenotype THEN RETURN; END IF;
  RETURN QUERY SELECT m.unit_id,m.blood_bank_id,b.name,m.verdict,m.distance_m,m.band,m.expires_at,m.unit_abo,m.unit_rhd,
      ST_Y(b.location::geometry), ST_X(b.location::geometry)
    FROM bn.rank_units(q.hospital_id,q.component,q.abo,q.rhd,q.severity,p_radius_m,true,p_limit) m JOIN bn.blood_bank b ON b.id=m.blood_bank_id
    ORDER BY (m.verdict='REVIEW'), m.k1, m.k2, m.expires_at, m.distance_m, m.unit_id LIMIT p_limit;
END $$;

-- ---------- the reservation write path ----------
CREATE FUNCTION bn.claim_units(p_request uuid, p_radius_m float8, p_hold interval)
RETURNS TABLE (reservation_id uuid, blood_bank_id uuid, unit_id uuid, verdict bn.compat_verdict, distance_m float8, expires_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=bn,public,pg_temp AS $$
#variable_conflict use_column
DECLARE q bn.blood_request; v_cap int; v_need int; v_got int; v_ids uuid[]; v_banks uuid[]; v_verdicts bn.compat_verdict[]; v_dist float8[];
BEGIN
  -- 1. Serialise all work on THIS request; different requests never block each other here.
  SELECT * INTO q FROM bn.blood_request WHERE id=p_request FOR UPDATE;
  IF NOT FOUND OR NOT (bn.ctx('role')='ADMIN' OR (bn.ctx('role')='HOSPITAL' AND q.hospital_id=bn.ctx_org())) THEN
    RAISE EXCEPTION 'request not found' USING ERRCODE='BN404'; END IF;
  IF q.special_phenotype THEN RAISE EXCEPTION 'special phenotype: automatic matching is disabled' USING ERRCODE='BN003'; END IF;
  IF q.status NOT IN ('OPEN','PARTIALLY_RESERVED','UNMET') THEN
    RAISE EXCEPTION 'request is %', q.status USING ERRCODE='BN001'; END IF;
  v_need := q.quantity - q.reserved_quantity - q.fulfilled_quantity;

  -- 2. Lock the best candidates. SKIP LOCKED: never queue behind a rival, take the next best unit.
  --    READ COMMITTED re-checks status on the latest row version after locking, so a unit
  --    committed as RESERVED since our snapshot is dropped here.
  --    Arrays, not a temp table: a temp table per call would bloat pg_class/pg_attribute.
  --    Pass 1 reads a few units per bank and group. Rivals may hold locks on exactly those, so if
  --    pass 1 comes up short, pass 2 reads everything. Our own locks from pass 1 are kept and reused.
  FOREACH v_cap IN ARRAY ARRAY[v_need+16, NULL] LOOP
  SELECT array_agg(p.id), array_agg(p.blood_bank_id), array_agg(p.verdict), array_agg(p.distance_m)
    INTO v_ids, v_banks, v_verdicts, v_dist
    FROM (SELECT u.id, u.blood_bank_id, m.verdict, m.distance_m
            FROM bn.rank_units(q.hospital_id,q.component,q.abo,q.rhd,q.severity,p_radius_m,false,v_cap) m
            JOIN bn.blood_unit u ON u.id=m.unit_id
           WHERE u.status='AVAILABLE'
           ORDER BY m.k1, m.k2, m.expires_at, m.distance_m, m.unit_id
           LIMIT v_need FOR UPDATE OF u SKIP LOCKED) p;
  v_got := coalesce(array_length(v_ids,1),0);
  EXIT WHEN v_got=v_need;
  END LOOP;

  IF v_got > 0 THEN
    UPDATE bn.blood_unit u SET status='RESERVED' WHERE u.id=ANY(v_ids);
    -- One reservation per bank, because a bank confirms and dispatches its own part.
    WITH p AS (SELECT * FROM unnest(v_ids,v_banks,v_verdicts,v_dist) AS t(uid,bank,verd,dist)),
    ins AS (INSERT INTO bn.reservation (request_id,hospital_id,blood_bank_id,hold_expires_at)
        SELECT q.id,q.hospital_id,p.bank,clock_timestamp()+p_hold FROM p GROUP BY p.bank
        RETURNING id AS rid, reservation.blood_bank_id AS bank)
    INSERT INTO bn.reservation_unit (reservation_id,unit_id,verdict,distance_m)
      SELECT ins.rid,p.uid,p.verd,p.dist FROM ins JOIN p ON p.bank=ins.bank;
  END IF;
  UPDATE bn.blood_request r SET reserved_quantity=r.reserved_quantity+v_got, updated_at=clock_timestamp(),
      first_reserved_at=coalesce(r.first_reserved_at, CASE WHEN v_got>0 THEN clock_timestamp() END),
      status=(CASE WHEN v_got=v_need THEN 'RESERVED' WHEN r.reserved_quantity+r.fulfilled_quantity+v_got>0 THEN 'PARTIALLY_RESERVED' ELSE 'UNMET' END)::bn.request_status
    WHERE r.id=q.id;
  RETURN QUERY SELECT ru.reservation_id,u.blood_bank_id,u.id,ru.verdict,ru.distance_m,u.expires_at
    FROM bn.reservation_unit ru JOIN bn.blood_unit u ON u.id=ru.unit_id WHERE ru.unit_id=ANY(v_ids) AND ru.released_at IS NULL;
END $$;

-- Every reservation state change goes through here: one place to get locking and authorisation right.
CREATE FUNCTION bn.transition_reservation(p_id uuid, p_to bn.reservation_status)
RETURNS TABLE (request_id uuid, hospital_id uuid, blood_bank_id uuid, unit_ids uuid[], simulation_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=bn,pg_temp AS $$
#variable_conflict use_column
DECLARE v bn.reservation; q bn.blood_request; v_role text := bn.ctx('role'); v_units uuid[]; n int;
BEGIN
  SELECT * INTO v FROM bn.reservation WHERE id=p_id;           -- request_id is immutable, safe to read unlocked
  IF NOT FOUND THEN RAISE EXCEPTION 'reservation not found' USING ERRCODE='BN404'; END IF;
  SELECT * INTO q FROM bn.blood_request WHERE id=v.request_id FOR UPDATE;
  SELECT * INTO v FROM bn.reservation WHERE id=p_id FOR UPDATE; -- re-read the state under lock
  IF NOT coalesce(v_role IN ('ADMIN','SYSTEM') OR (v_role='HOSPITAL' AND v.hospital_id=bn.ctx_org())
                  OR (v_role='BLOOD_BANK' AND v.blood_bank_id=bn.ctx_org()), false) THEN
    RAISE EXCEPTION 'reservation not found' USING ERRCODE='BN404'; END IF;
  IF NOT ((v.status='HELD' AND p_to IN ('CONFIRMED','CANCELLED','EXPIRED')) OR
          (v.status='CONFIRMED' AND p_to IN ('DISPATCHED','CANCELLED')) OR
          (v.status='DISPATCHED' AND p_to='RECEIVED')) THEN
    RAISE EXCEPTION 'cannot move reservation from % to %', v.status, p_to USING ERRCODE='BN001'; END IF;
  IF (p_to IN ('CONFIRMED','DISPATCHED') AND v_role='HOSPITAL') OR (p_to='RECEIVED' AND v_role='BLOOD_BANK')
     OR (p_to='EXPIRED' AND v_role<>'SYSTEM') THEN
    RAISE EXCEPTION '% may not perform this transition', v_role USING ERRCODE='BN403'; END IF;
  IF p_to='CONFIRMED' AND v.hold_expires_at <= clock_timestamp() THEN
    RAISE EXCEPTION 'the hold has expired' USING ERRCODE='BN002'; END IF;

  -- PL/pgSQL runs a new snapshot per statement in READ COMMITTED, so this sees the latest lines.
  SELECT array_agg(id ORDER BY id) INTO v_units FROM (
    SELECT u.id FROM bn.blood_unit u WHERE u.id IN
      (SELECT ru.unit_id FROM bn.reservation_unit ru WHERE ru.reservation_id=p_id AND ru.released_at IS NULL)
    ORDER BY u.id FOR UPDATE) s;
  n := coalesce(array_length(v_units,1),0);

  UPDATE bn.reservation SET status=p_to, updated_at=clock_timestamp() WHERE id=p_id;
  IF p_to IN ('CANCELLED','EXPIRED') THEN
    UPDATE bn.reservation_unit SET released_at=clock_timestamp() WHERE reservation_id=p_id AND released_at IS NULL;
    UPDATE bn.blood_unit SET status=(CASE WHEN expires_at<=clock_timestamp() THEN 'EXPIRED' ELSE 'AVAILABLE' END)::bn.unit_status WHERE id=ANY(v_units);
    UPDATE bn.blood_request r SET reserved_quantity=r.reserved_quantity-n, updated_at=clock_timestamp(),
      status=(CASE WHEN r.status='CANCELLED' THEN 'CANCELLED' WHEN r.reserved_quantity-n+r.fulfilled_quantity>0 THEN 'PARTIALLY_RESERVED' ELSE 'OPEN' END)::bn.request_status WHERE r.id=v.request_id;
  ELSIF p_to='DISPATCHED' THEN
    UPDATE bn.blood_unit SET status='DISPATCHED' WHERE id=ANY(v_units);
  ELSIF p_to='RECEIVED' THEN
    UPDATE bn.blood_request r SET reserved_quantity=r.reserved_quantity-n, fulfilled_quantity=r.fulfilled_quantity+n, updated_at=clock_timestamp(),
      status=(CASE WHEN r.fulfilled_quantity+n=r.quantity THEN 'FULFILLED' ELSE r.status::text END)::bn.request_status WHERE r.id=v.request_id;
  END IF;
  RETURN QUERY SELECT v.request_id,v.hospital_id,v.blood_bank_id,coalesce(v_units,'{}'),q.simulation_id;
END $$;

-- Live invariant check used by tests, the simulator and the command centre.
CREATE FUNCTION bn.integrity_report() RETURNS TABLE (check_name text, violations bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=bn,pg_temp AS $$
  SELECT 'double_booked_units', count(*) FROM (SELECT unit_id FROM bn.reservation_unit WHERE released_at IS NULL GROUP BY unit_id HAVING count(*)>1) x
  UNION ALL SELECT 'reserved_unit_without_claim', count(*) FROM bn.blood_unit u WHERE u.status='RESERVED' AND NOT EXISTS (SELECT 1 FROM bn.reservation_unit ru WHERE ru.unit_id=u.id AND ru.released_at IS NULL)
  UNION ALL SELECT 'claimed_unit_not_reserved', count(*) FROM bn.reservation_unit ru JOIN bn.blood_unit u ON u.id=ru.unit_id WHERE ru.released_at IS NULL AND u.status NOT IN ('RESERVED','DISPATCHED')
  UNION ALL SELECT 'incompatible_claims', count(*) FROM bn.reservation_unit ru JOIN bn.reservation s ON s.id=ru.reservation_id JOIN bn.blood_request q ON q.id=s.request_id JOIN bn.blood_unit u ON u.id=ru.unit_id
     WHERE NOT EXISTS (SELECT 1 FROM bn.compatibility_rule c WHERE c.component=q.component AND c.recipient_abo=q.abo AND c.recipient_rhd=q.rhd AND c.unit_abo=u.abo AND c.unit_rhd=u.rhd AND c.verdict<>'REVIEW' AND u.component=q.component)
  UNION ALL SELECT 'request_counter_drift', count(*) FROM bn.blood_request q
     LEFT JOIN (SELECT s.request_id, count(*) FILTER (WHERE s.status IN ('HELD','CONFIRMED','DISPATCHED')) AS live FROM bn.reservation s JOIN bn.reservation_unit ru ON ru.reservation_id=s.id AND ru.released_at IS NULL GROUP BY 1) x ON x.request_id=q.id
     WHERE q.reserved_quantity<>coalesce(x.live,0)
$$;

-- ---------- row-level security ----------
ALTER TABLE bn.blood_unit ENABLE ROW LEVEL SECURITY;
ALTER TABLE bn.blood_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE bn.reservation ENABLE ROW LEVEL SECURITY;
ALTER TABLE bn.reservation_unit ENABLE ROW LEVEL SECURITY;
ALTER TABLE bn.donor ENABLE ROW LEVEL SECURITY;
ALTER TABLE bn.audit_log ENABLE ROW LEVEL SECURITY;

-- (SELECT f()) makes the planner evaluate the context once per query, not once per row.
CREATE POLICY reservation_read ON bn.reservation FOR SELECT USING (
  (SELECT bn.ctx('role')) IN ('ADMIN','SYSTEM') OR ((SELECT bn.ctx('role'))='HOSPITAL' AND hospital_id=(SELECT bn.ctx_org()))
  OR ((SELECT bn.ctx('role'))='BLOOD_BANK' AND blood_bank_id=(SELECT bn.ctx_org())));
CREATE POLICY reservation_unit_read ON bn.reservation_unit FOR SELECT USING (EXISTS (SELECT 1 FROM bn.reservation s WHERE s.id=reservation_id));
CREATE POLICY request_read ON bn.blood_request FOR SELECT USING (
  (SELECT bn.ctx('role')) IN ('ADMIN','SYSTEM') OR ((SELECT bn.ctx('role'))='HOSPITAL' AND hospital_id=(SELECT bn.ctx_org()))
  OR ((SELECT bn.ctx('role'))='BLOOD_BANK' AND EXISTS (SELECT 1 FROM bn.reservation s WHERE s.request_id=blood_request.id AND s.blood_bank_id=(SELECT bn.ctx_org()))));
CREATE POLICY request_insert ON bn.blood_request FOR INSERT WITH CHECK (
  (SELECT bn.ctx('role'))='ADMIN' OR ((SELECT bn.ctx('role'))='HOSPITAL' AND hospital_id=(SELECT bn.ctx_org())));
CREATE POLICY request_update ON bn.blood_request FOR UPDATE USING (
  (SELECT bn.ctx('role'))='ADMIN' OR ((SELECT bn.ctx('role'))='HOSPITAL' AND hospital_id=(SELECT bn.ctx_org())));
CREATE POLICY unit_admin ON bn.blood_unit FOR SELECT USING ((SELECT bn.ctx('role')) IN ('ADMIN','SYSTEM'));
CREATE POLICY unit_own_bank ON bn.blood_unit FOR ALL USING ((SELECT bn.ctx('role'))='BLOOD_BANK' AND blood_bank_id=(SELECT bn.ctx_org()));
CREATE POLICY unit_reserved_by_me ON bn.blood_unit FOR SELECT USING ((SELECT bn.ctx('role'))='HOSPITAL' AND id IN (SELECT ru.unit_id FROM bn.reservation_unit ru));
CREATE POLICY unit_system ON bn.blood_unit FOR UPDATE USING ((SELECT bn.ctx('role'))='SYSTEM');
CREATE POLICY donor_own_bank ON bn.donor FOR SELECT USING ((SELECT bn.ctx('role'))='BLOOD_BANK' AND blood_bank_id=(SELECT bn.ctx_org()));
CREATE POLICY audit_admin ON bn.audit_log FOR SELECT USING ((SELECT bn.ctx('role'))='ADMIN');

-- ---------- least-privilege grants (bn_app is NOT the owner, so RLS applies to it) ----------
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA bn FROM PUBLIC;
GRANT USAGE ON SCHEMA bn TO bn_app;
GRANT SELECT ON bn.district,bn.hospital,bn.blood_bank,bn.compatibility_rule,bn.simulation_run,bn.activity_feed,bn.outbox_event,
  bn.blood_unit,bn.blood_request,bn.reservation,bn.reservation_unit,bn.donor,bn.audit_log,bn.app_user,bn.refresh_token,bn.idempotency_key,bn.processed_event TO bn_app;
GRANT INSERT ON bn.hospital,bn.blood_bank,bn.app_user,bn.refresh_token,bn.blood_request,bn.blood_unit,bn.outbox_event,bn.idempotency_key,bn.processed_event,bn.activity_feed,bn.simulation_run TO bn_app;
GRANT UPDATE (used_at,revoked_at) ON bn.refresh_token TO bn_app;
GRANT UPDATE (response) ON bn.idempotency_key TO bn_app;
GRANT UPDATE (published_at,attempts,last_error) ON bn.outbox_event TO bn_app;
GRANT UPDATE (status,result,finished_at) ON bn.simulation_run TO bn_app;
GRANT UPDATE (status,updated_at) ON bn.blood_request TO bn_app;
GRANT UPDATE (status) ON bn.blood_unit TO bn_app;
GRANT UPDATE (is_operational) ON bn.blood_bank TO bn_app;
GRANT UPDATE (is_active) ON bn.app_user TO bn_app;
GRANT EXECUTE ON FUNCTION bn.audit_access(text,text,uuid),bn.ctx(text),bn.ctx_org(),bn.find_matches(uuid,float8,int),bn.claim_units(uuid,float8,interval),
  bn.transition_reservation(uuid,bn.reservation_status),bn.integrity_report(),bn.ensure_audit_partitions(int) TO bn_app;

-- ---------- concurrency laboratory: isolated, deliberately UNPROTECTED tables ----------
CREATE SCHEMA lab;
CREATE TABLE lab.unit (run uuid, id int, status text NOT NULL DEFAULT 'AVAILABLE', PRIMARY KEY (run,id));
CREATE TABLE lab.booking (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run uuid NOT NULL, unit_id int NOT NULL, contender int NOT NULL);
CREATE INDEX lab_booking_ix ON lab.booking (run,unit_id);
GRANT USAGE ON SCHEMA lab TO bn_app; GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA lab TO bn_app;

-- ---------- compatibility matrix (frozen copy, asserted equal to app/domain/compatibility.py) ----------
INSERT INTO bn.compatibility_rule VALUES
('WHOLE_BLOOD', 'O', 'POS', 'O', 'POS', 'IDENTICAL'),
('WHOLE_BLOOD', 'O', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('WHOLE_BLOOD', 'O', 'NEG', 'O', 'POS', 'REVIEW'),
('WHOLE_BLOOD', 'O', 'NEG', 'O', 'NEG', 'IDENTICAL'),
('WHOLE_BLOOD', 'A', 'POS', 'A', 'POS', 'IDENTICAL'),
('WHOLE_BLOOD', 'A', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('WHOLE_BLOOD', 'A', 'NEG', 'A', 'POS', 'REVIEW'),
('WHOLE_BLOOD', 'A', 'NEG', 'A', 'NEG', 'IDENTICAL'),
('WHOLE_BLOOD', 'B', 'POS', 'B', 'POS', 'IDENTICAL'),
('WHOLE_BLOOD', 'B', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('WHOLE_BLOOD', 'B', 'NEG', 'B', 'POS', 'REVIEW'),
('WHOLE_BLOOD', 'B', 'NEG', 'B', 'NEG', 'IDENTICAL'),
('WHOLE_BLOOD', 'AB', 'POS', 'AB', 'POS', 'IDENTICAL'),
('WHOLE_BLOOD', 'AB', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('WHOLE_BLOOD', 'AB', 'NEG', 'AB', 'POS', 'REVIEW'),
('WHOLE_BLOOD', 'AB', 'NEG', 'AB', 'NEG', 'IDENTICAL'),
('RED_CELLS', 'O', 'POS', 'O', 'POS', 'IDENTICAL'),
('RED_CELLS', 'O', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'O', 'NEG', 'O', 'POS', 'REVIEW'),
('RED_CELLS', 'O', 'NEG', 'O', 'NEG', 'IDENTICAL'),
('RED_CELLS', 'A', 'POS', 'O', 'POS', 'COMPATIBLE'),
('RED_CELLS', 'A', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'A', 'POS', 'A', 'POS', 'IDENTICAL'),
('RED_CELLS', 'A', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'A', 'NEG', 'O', 'POS', 'REVIEW'),
('RED_CELLS', 'A', 'NEG', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'A', 'NEG', 'A', 'POS', 'REVIEW'),
('RED_CELLS', 'A', 'NEG', 'A', 'NEG', 'IDENTICAL'),
('RED_CELLS', 'B', 'POS', 'O', 'POS', 'COMPATIBLE'),
('RED_CELLS', 'B', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'B', 'POS', 'B', 'POS', 'IDENTICAL'),
('RED_CELLS', 'B', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'B', 'NEG', 'O', 'POS', 'REVIEW'),
('RED_CELLS', 'B', 'NEG', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'B', 'NEG', 'B', 'POS', 'REVIEW'),
('RED_CELLS', 'B', 'NEG', 'B', 'NEG', 'IDENTICAL'),
('RED_CELLS', 'AB', 'POS', 'O', 'POS', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'A', 'POS', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'B', 'POS', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'POS', 'AB', 'POS', 'IDENTICAL'),
('RED_CELLS', 'AB', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'NEG', 'O', 'POS', 'REVIEW'),
('RED_CELLS', 'AB', 'NEG', 'O', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'NEG', 'A', 'POS', 'REVIEW'),
('RED_CELLS', 'AB', 'NEG', 'A', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'NEG', 'B', 'POS', 'REVIEW'),
('RED_CELLS', 'AB', 'NEG', 'B', 'NEG', 'COMPATIBLE'),
('RED_CELLS', 'AB', 'NEG', 'AB', 'POS', 'REVIEW'),
('RED_CELLS', 'AB', 'NEG', 'AB', 'NEG', 'IDENTICAL'),
('PLATELETS', 'O', 'POS', 'O', 'POS', 'IDENTICAL'),
('PLATELETS', 'O', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'A', 'POS', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'B', 'POS', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLATELETS', 'O', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'NEG', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'O', 'NEG', 'O', 'NEG', 'IDENTICAL'),
('PLATELETS', 'O', 'NEG', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'O', 'NEG', 'A', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'NEG', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'O', 'NEG', 'B', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'O', 'NEG', 'AB', 'POS', 'REVIEW'),
('PLATELETS', 'O', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'A', 'POS', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'POS', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'A', 'POS', 'A', 'POS', 'IDENTICAL'),
('PLATELETS', 'A', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'A', 'POS', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'POS', 'B', 'NEG', 'REVIEW'),
('PLATELETS', 'A', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLATELETS', 'A', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'A', 'NEG', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'A', 'NEG', 'IDENTICAL'),
('PLATELETS', 'A', 'NEG', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'B', 'NEG', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'AB', 'POS', 'REVIEW'),
('PLATELETS', 'A', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'B', 'POS', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'POS', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'B', 'POS', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'POS', 'A', 'NEG', 'REVIEW'),
('PLATELETS', 'B', 'POS', 'B', 'POS', 'IDENTICAL'),
('PLATELETS', 'B', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'B', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLATELETS', 'B', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'B', 'NEG', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'A', 'NEG', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'B', 'NEG', 'IDENTICAL'),
('PLATELETS', 'B', 'NEG', 'AB', 'POS', 'REVIEW'),
('PLATELETS', 'B', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'AB', 'POS', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'A', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'B', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'POS', 'AB', 'POS', 'IDENTICAL'),
('PLATELETS', 'AB', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLATELETS', 'AB', 'NEG', 'O', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'O', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'A', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'A', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'B', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'B', 'NEG', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'AB', 'POS', 'REVIEW'),
('PLATELETS', 'AB', 'NEG', 'AB', 'NEG', 'IDENTICAL'),
('PLASMA', 'O', 'POS', 'O', 'POS', 'IDENTICAL'),
('PLASMA', 'O', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'A', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'B', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'O', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'O', 'NEG', 'IDENTICAL'),
('PLASMA', 'O', 'NEG', 'A', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'A', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'B', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'B', 'NEG', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'O', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'A', 'POS', 'A', 'POS', 'IDENTICAL'),
('PLASMA', 'A', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('PLASMA', 'A', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'A', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'A', 'NEG', 'A', 'POS', 'COMPATIBLE'),
('PLASMA', 'A', 'NEG', 'A', 'NEG', 'IDENTICAL'),
('PLASMA', 'A', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'A', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'B', 'POS', 'B', 'POS', 'IDENTICAL'),
('PLASMA', 'B', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('PLASMA', 'B', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'B', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'B', 'NEG', 'B', 'POS', 'COMPATIBLE'),
('PLASMA', 'B', 'NEG', 'B', 'NEG', 'IDENTICAL'),
('PLASMA', 'B', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'B', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'AB', 'POS', 'AB', 'POS', 'IDENTICAL'),
('PLASMA', 'AB', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('PLASMA', 'AB', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('PLASMA', 'AB', 'NEG', 'AB', 'NEG', 'IDENTICAL'),
('CRYO', 'O', 'POS', 'O', 'POS', 'IDENTICAL'),
('CRYO', 'O', 'POS', 'O', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'A', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'B', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'O', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'O', 'NEG', 'IDENTICAL'),
('CRYO', 'O', 'NEG', 'A', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'A', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'B', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'B', 'NEG', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'O', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'A', 'POS', 'O', 'POS', 'REVIEW'),
('CRYO', 'A', 'POS', 'O', 'NEG', 'REVIEW'),
('CRYO', 'A', 'POS', 'A', 'POS', 'IDENTICAL'),
('CRYO', 'A', 'POS', 'A', 'NEG', 'COMPATIBLE'),
('CRYO', 'A', 'POS', 'B', 'POS', 'REVIEW'),
('CRYO', 'A', 'POS', 'B', 'NEG', 'REVIEW'),
('CRYO', 'A', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'A', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'A', 'NEG', 'O', 'POS', 'REVIEW'),
('CRYO', 'A', 'NEG', 'O', 'NEG', 'REVIEW'),
('CRYO', 'A', 'NEG', 'A', 'POS', 'COMPATIBLE'),
('CRYO', 'A', 'NEG', 'A', 'NEG', 'IDENTICAL'),
('CRYO', 'A', 'NEG', 'B', 'POS', 'REVIEW'),
('CRYO', 'A', 'NEG', 'B', 'NEG', 'REVIEW'),
('CRYO', 'A', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'A', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'B', 'POS', 'O', 'POS', 'REVIEW'),
('CRYO', 'B', 'POS', 'O', 'NEG', 'REVIEW'),
('CRYO', 'B', 'POS', 'A', 'POS', 'REVIEW'),
('CRYO', 'B', 'POS', 'A', 'NEG', 'REVIEW'),
('CRYO', 'B', 'POS', 'B', 'POS', 'IDENTICAL'),
('CRYO', 'B', 'POS', 'B', 'NEG', 'COMPATIBLE'),
('CRYO', 'B', 'POS', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'B', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'B', 'NEG', 'O', 'POS', 'REVIEW'),
('CRYO', 'B', 'NEG', 'O', 'NEG', 'REVIEW'),
('CRYO', 'B', 'NEG', 'A', 'POS', 'REVIEW'),
('CRYO', 'B', 'NEG', 'A', 'NEG', 'REVIEW'),
('CRYO', 'B', 'NEG', 'B', 'POS', 'COMPATIBLE'),
('CRYO', 'B', 'NEG', 'B', 'NEG', 'IDENTICAL'),
('CRYO', 'B', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'B', 'NEG', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'AB', 'POS', 'O', 'POS', 'REVIEW'),
('CRYO', 'AB', 'POS', 'O', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'POS', 'A', 'POS', 'REVIEW'),
('CRYO', 'AB', 'POS', 'A', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'POS', 'B', 'POS', 'REVIEW'),
('CRYO', 'AB', 'POS', 'B', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'POS', 'AB', 'POS', 'IDENTICAL'),
('CRYO', 'AB', 'POS', 'AB', 'NEG', 'COMPATIBLE'),
('CRYO', 'AB', 'NEG', 'O', 'POS', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'O', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'A', 'POS', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'A', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'B', 'POS', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'B', 'NEG', 'REVIEW'),
('CRYO', 'AB', 'NEG', 'AB', 'POS', 'COMPATIBLE'),
('CRYO', 'AB', 'NEG', 'AB', 'NEG', 'IDENTICAL');
